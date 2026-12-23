from dataclasses import dataclass
import functools
import io
import logging
import time
from math import floor
import os
from datetime import datetime, timedelta, timezone
import sys
from typing import Optional
from click import wrap_text
from zoneinfo import ZoneInfo
import requests
import boto3
import aio_pika
import asyncio
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from .db import get_all_from_db, load_index_from_db
from timezonefinder import TimezoneFinder
from contextlib import asynccontextmanager
from aiormq.exceptions import ChannelInvalidStateError
from asgiref.sync import sync_to_async
from apps.webcam.models import Region, RegionHighway, Webcam
from apps.consumer.models import ImageIndex
from apps.shared.status import get_recent_timestamps, calculate_camera_status
from botocore.config import Config
from django.contrib.gis.geos import Point
from django.db import close_old_connections, connections, OperationalError, InterfaceError
from apps.webcam.enums import (
    CAMERA_DIFF_FIELDS,
    CAMERA_FIELD_MAPPING,
)


tf = TimezoneFinder()

APP_DIR = Path(__file__).resolve().parent
FONT = ImageFont.truetype(f'{APP_DIR}/static/BCSans.otf', size=14)
FONT_LARGE = ImageFont.truetype(f'{APP_DIR}/static/BCSans.otf', size=24)
# PVC path to original images for RIDE
PVC_ORIGINAL_PATH = os.getenv("PVC_ORIGINAL_PATH", "")
# PVC path to watermarked images with timestamp for ReplayTheDay
PVC_WATERMARKED_PATH = os.getenv("PVC_WATERMARKED_PATH")
# PVC path to watermarked images for current DriveBC without timestamp
DRIVEBC_PVC_WATERMARKED_PATH = os.getenv("DRIVEBC_PVC_WATERMARKED_PATH")

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.propagate = False


# Remove any default handlers
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)

def read_bool_setting(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default

    normalized = value.strip().lower()
    if normalized not in {"true", "false"}:
        raise ValueError(f"{name} must be either 'true' or 'false'")
    return normalized == "true"


def read_positive_int_setting(name: str) -> int | None:
    value = os.getenv(name)
    if value is None:
        return None

    try:
        parsed_value = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc

    if parsed_value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed_value


# Environment variables
S3_BUCKET = os.getenv("S3_BUCKET")
S3_REGION = os.getenv("S3_REGION")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY")
S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL")
S3_UPLOAD_ENABLED = read_bool_setting("S3_UPLOAD_ENABLED", default=True)
QUEUE_TTL_MS = read_positive_int_setting("RABBITMQ_QUEUE_TTL_MS")
QUEUE_MAX_BYTES = int(os.getenv("RABBITMQ_QUEUE_MAX_BYTES", "209715200"))
EXCHANGE_NAME = os.getenv("RABBITMQ_EXCHANGE_NAME")
CAMERA_CACHE_REFRESH_SECONDS = int(os.getenv("CAMERA_CACHE_REFRESH_SECONDS", "60"))

RABBITMQ_HEARTBEAT = int(os.getenv("RABBITMQ_HEARTBEAT", "60"))
RABBITMQ_TIMEOUT = int(os.getenv("RABBITMQ_TIMEOUT", "30"))
RABBITMQ_RECONNECT_INTERVAL = int(os.getenv("RABBITMQ_RECONNECT_INTERVAL", "5"))

# DB resilience settings
DB_RETRY_ATTEMPTS = max(1, int(os.getenv("DB_RETRY_ATTEMPTS", "5")))
DB_RETRY_BASE_DELAY = float(os.getenv("DB_RETRY_BASE_DELAY", "2"))  # seconds, doubles each attempt
DB_MAX_CONSECUTIVE_FAILURES = int(os.getenv("DB_MAX_CONSECUTIVE_FAILURES", "5"))

# S3 client configuration
config = Config(
    signature_version='s3v4',
    retries={'max_attempts': 10},
    s3={
        'payload_signing_enabled': False,
        'checksum_validation': False,
        'enable_checksum': False,
        'addressing_style': 'path',
        'use_expect_continue': False
    }
)
# S3 client
s3_client = boto3.client(
    "s3",
    region_name=S3_REGION,
    aws_access_key_id=S3_ACCESS_KEY,
    aws_secret_access_key=S3_SECRET_KEY,
    endpoint_url=S3_ENDPOINT_URL,
    config=config
)

index_db = [] # image index loaded from DB
stop_event = asyncio.Event()

db_data = []  # cached camera metadata from SQL
last_camera_refresh = {}
image_invalid = False

_consecutive_db_failures = 0


DEFAULT_TIMEZONE = 'America/Vancouver'


def db_retry(func):
    """
    Retry a sync ORM function when the DB connection is dead, with exponential backoff.

    Discards all (thread-local) connections on failure so the next attempt opens a
    fresh one. After DB_RETRY_ATTEMPTS failures the exception is re-raised and the
    consecutive-failure counter is incremented (used by consume_queue to exit).
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        global _consecutive_db_failures
        for attempt in range(1, DB_RETRY_ATTEMPTS + 1):
            try:
                close_old_connections()
                result = func(*args, **kwargs)
                _consecutive_db_failures = 0
                return result
            except (OperationalError, InterfaceError) as e:
                # Covers both the default PostGIS DB and "mssql"
                connections.close_all()
                if attempt == DB_RETRY_ATTEMPTS:
                    _consecutive_db_failures += 1
                    logger.error(
                        "DB call %s failed after %d attempts (%d consecutive): %s",
                        func.__name__, attempt, _consecutive_db_failures, e,
                    )
                    raise
                delay = DB_RETRY_BASE_DELAY * 2 ** (attempt - 1)
                logger.warning(
                    "DB call %s failed (%s). Retry %d/%d in %.0fs",
                    func.__name__, e, attempt, DB_RETRY_ATTEMPTS, delay,
                )
                time.sleep(delay)
        # Unreachable while DB_RETRY_ATTEMPTS >= 1; makes the failure path explicit
        raise RuntimeError(f"db_retry exhausted without return/raise for {func.__name__}")
    return wrapper


async def on_reconnect(conn):
    logger.info("RabbitMQ connection re-established")
    global last_activity
    last_activity = time.time()

async def on_close(conn, exc=None):
    logger.warning(f"RabbitMQ connection closed: {exc}")

async def on_channel_close(ch, exc=None):
    logger.warning(f"RabbitMQ channel closed: {exc}")


async def setup_rabbitmq(rb_url: str, name: str):
    connection = await aio_pika.connect_robust(
        rb_url,
        heartbeat=RABBITMQ_HEARTBEAT,
        timeout=RABBITMQ_TIMEOUT,
        reconnect_interval=RABBITMQ_RECONNECT_INTERVAL,
        fail_fast=False,
    )
    logger.info(f"RabbitMQ connection established for {name}.")
    connection.reconnect_callbacks.add(on_reconnect)
    connection.close_callbacks.add(on_close)

    channel = await connection.channel()
    logger.info(f"RabbitMQ channel created for {name}.")
    channel.close_callbacks.add(on_channel_close)

    exchange = await channel.declare_exchange(
        EXCHANGE_NAME,
        type=aio_pika.ExchangeType.FANOUT,
        durable=True,
    )

    queue_arguments = {
        "x-max-length-bytes": QUEUE_MAX_BYTES,
        "x-queue-type": "quorum",
    }
    if QUEUE_TTL_MS is not None:
        queue_arguments["x-expires"] = QUEUE_TTL_MS

    queue = await channel.declare_queue(
        os.getenv("RABBITMQ_QUEUE_NAME_OVERRIDE") or os.getenv("RABBITMQ_QUEUE_NAME"),
        durable=True,
        exclusive=False,
        auto_delete=False,
        arguments=queue_arguments,
    )

    await queue.bind(exchange)

    return connection, queue

async def consume_queue(queue, name: str):
    async with queue.iterator() as queue_iter:
        async for message in queue_iter:
            if stop_event.is_set():
                logger.info(f"Stop requested. Breaking consume loop for {name}.")
                break

            try:
                await process_message(message)
            except Exception as e:
                logging.exception(f"Error processing message from {name}: {e}")
                # Backstop: if the DB stays unreachable after repeated retries, don't
                # swallow the error forever. Exit so the orchestrator restarts the pod.
                if _consecutive_db_failures >= DB_MAX_CONSECUTIVE_FAILURES:
                    logger.critical(
                        "DB unavailable after repeated retries. Exiting so the container restarts."
                    )
                    os._exit(1)  # deliberate hard exit; sys.exit won't reliably end the process from here

async def consume_from(rb_url: str, name: str):
    while not stop_event.is_set():
        connection = None

        try:
            connection, queue = await setup_rabbitmq(rb_url, name)

            logger.info(f"Starting message consumption from {name}...")
            await consume_queue(queue, name)

        except asyncio.CancelledError:
            logger.info(f"Consumer cancelled from {name}; shutting down.")
            raise

        except (
            aio_pika.exceptions.AMQPConnectionError,
            aio_pika.exceptions.ConnectionClosed,
            aio_pika.exceptions.ChannelClosed,
            ChannelInvalidStateError,
        ) as e:
            logger.warning(f"RabbitMQ connection/channel lost from {name}: {e}. Reconnecting...")

        except Exception as e:
            logger.exception(f"Unexpected error from {name}: {e}. Reconnecting...")

        finally:
            logger.info("Cleaning up RabbitMQ resources...")
            if connection and not connection.is_closed:
                await connection.close()

        if not stop_event.is_set():
            logger.info(f"Waiting {RABBITMQ_RECONNECT_INTERVAL}s before reconnecting...")
            await asyncio.sleep(RABBITMQ_RECONNECT_INTERVAL)

    logger.info("Consumer stopped.")



async def parse_rows(rb_url: str):
    """
    Loads camera rows from DB and prepares DB metadata for this RabbitMQ URL.
    Raises an exception if no data is available.
    """
    logger.info("Fetching DB camera rows for %s", rb_url)

    rows = await sync_to_async(db_retry(get_all_from_db))()
    db_data = process_camera_rows(rows)

    if not db_data:
        raise RuntimeError(
            f"No camera data available for watermarking. Consumer ({rb_url}) exiting."
        )

    logger.info("DB camera data loaded for %s (%d rows).", rb_url, len(db_data))
    return db_data


async def run_consumer():
    """
    Launch consumers for Gold and GoldDR in parallel.
    Each consumer listens to its own RabbitMQ instance.
    """
    gold_url = os.getenv("RABBITMQ_URL_GOLD")
    golddr_url = os.getenv("RABBITMQ_URL_GOLDDR")

    if not gold_url and not golddr_url:
        raise RuntimeError("No RabbitMQ URLs configured. At least one is required.")

    tasks = []

    if gold_url:
        logger.info("Starting GOLD consumer...")
        tasks.append(asyncio.create_task(consume_from(gold_url, "GOLD")))
        # pass

    if golddr_url:
        logger.info("Starting GOLDDR consumer...")
        tasks.append(asyncio.create_task(consume_from(golddr_url, "GOLDDR")))
        # pass

    logger.info("All configured RabbitMQ consumers started.")

    # Wait until stop_event is set (SIGTERM / SIGINT)
    try:
        await stop_event.wait()
    finally:
        logger.info("Stop event received; cancelling consumers...")
        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("All consumers stopped.")

def shutdown():
    """Signal handler to gracefully stop the consumer."""
    logger.info("Received shutdown signal.")
    stop_event.set()

async def process_message(message: aio_pika.IncomingMessage):
    """Process a single message; the ack/nack decision depends on the error type."""
    try:
        await _handle_message(message)
    except (OperationalError, InterfaceError):
        # Critical and retryable: DB was unreachable even after db_retry.
        # Put the message back so it isn't lost, and re-raise so
        # consume_queue's consecutive-failure backstop still counts it.
        logger.exception("DB error processing message; requeueing")
        await message.nack(requeue=True)
        raise
    except Exception:
        # Non-retryable (bad image, bad headers, bug): drop it so it can't loop forever.
        logger.exception("Non-retryable error processing message; discarding")
        await message.reject(requeue=False)
    else:
        await message.ack()


async def _handle_message(message: aio_pika.IncomingMessage):
    filename = message.headers.get("filename", "unknown.jpg")
    camera_id = filename.split("_")[0].split(".")[0]
    timestamp_utc = message.headers.get("timestamp", "unknown")
    camera_status = await sync_to_async(db_retry(calculate_camera_status))(camera_id, timestamp_utc)

    timestamp_local = await sync_to_async(db_retry(generate_local_timestamp))(
        db_data, camera_id, timestamp_utc
    )

    try:
        await asyncio.wait_for(
            handle_image_message(camera_id, message.body, timestamp_local, camera_status),
            timeout=120
        )
    except asyncio.TimeoutError:
        logger.error(f"Processing timeout for camera {camera_id}")

    logger.info("Processed message for camera %s.", camera_id)


def process_camera_rows(rows):
    if not rows:
        logger.error("No camera rows found in the database.")
        return []

    camera_list = []
    for row in rows:
        camera_obj = {
            'id': row.id if hasattr(row, 'id') else '',
            'cam_internet_name': row.cam_internetname if hasattr(row, 'cam_internetname') else '',
            'cam_internet_caption': row.cam_internetcaption if hasattr(row, 'cam_internetcaption') else '',
            'cam_internet_comments': row.cam_internetcomments if hasattr(row, 'cam_internetcomments') else '',
            'cam_locations_orientation': row.cam_locationsorientation if hasattr(row, 'cam_locationsorientation') else '',
            'cam_locations_geo_latitude': row.cam_locationsgeo_latitude if hasattr(row, 'cam_locationsgeo_latitude') else '',
            'cam_locations_geo_longitude': row.cam_locationsgeo_longitude if hasattr(row, 'cam_locationsgeo_longitude') else '',
            'cam_locations_segment': row.cam_locationssegment if hasattr(row, 'cam_locationssegment') else '',
            'cam_locations_lrs_node': row.cam_locationslrs_node if hasattr(row, 'cam_locationslrs_node') else '',
            'cam_locations_region': row.cam_locationsregion if hasattr(row, 'cam_locationsregion') else '',
            'cam_locations_highway': row.cam_locationshighway if hasattr(row, 'cam_locationshighway') else '',
            'cam_locations_highway_section': row.cam_locationshighway_section if hasattr(row, 'cam_locationshighway_section') else '',
            'cam_locations_elevation': row.cam_locationselevation if hasattr(row, 'cam_locationselevation') else '',
            'update_period_mean': 300,
            'update_period_stddev': 60,
            'dbc_mark': row.cam_internetdbc_mark if hasattr(row, 'cam_internetdbc_mark') else '',
            'is_on': not row.cam_controldisabled if hasattr(row, 'cam_controldisabled') else True,
            'cam_controldisappear': not row.cam_controldisappear if hasattr(row, 'cam_controldisappear') else True,
            'cam_maintenanceis_on_demand': row.cam_maintenanceis_on_demand if hasattr(row, 'cam_maintenanceis_on_demand') else False,
            'is_new': row.isnew if hasattr(row, 'isnew') else False,
            'seq': row.seq if hasattr(row, 'seq') else 0,
            'cam_locationsweather_station': row.cam_locationsweather_station if hasattr(row, 'cam_locationsweather_station') else '',

        }
        camera_list.append(camera_obj)
    return camera_list


def get_timezone(webcam):
    lat_str = webcam.get('cam_locations_geo_latitude')
    lon_str = webcam.get('cam_locations_geo_longitude')

    if not lat_str or not lon_str:
        return DEFAULT_TIMEZONE

    try:
        lat = float(lat_str)
        lon = float(lon_str)
    except (ValueError, TypeError):
        return DEFAULT_TIMEZONE

    tz_name = tf.timezone_at(lat=lat, lng=lon)
    return tz_name if tz_name else DEFAULT_TIMEZONE

def watermark(webcam: any, image_data: bytes, tz: str, timestamp: str) -> bytes:
    try:
        if image_data is None:
            return None

        raw = Image.open(io.BytesIO(image_data))
        width, height = raw.size
        if width > 800:
            ratio = 800 / width
            width = 800
            height = floor(height * ratio)
            raw = raw.resize((width, height))

        stamped = Image.new('RGB', (width, height + 18))
        pen = ImageDraw.Draw(stamped)

        stamped.paste(raw)  # leaves 18 pixel black bar left at bottom
        dt = datetime.strptime(timestamp, "%Y%m%d%H%M%S%f")

        # Localize the naive datetime to the given timezone
        dt_local = dt.replace(tzinfo=ZoneInfo(tz))

        month = dt_local.strftime('%b')
        day = dt_local.strftime('%d')
        timestamp = (
            f'{month} {day}, '
            f'{dt_local.strftime("%Y %I:%M:%S %p %Z")}'
        )
        pen.text((width - 3,  height + 14), timestamp, fill="white",
                     anchor='rs', font=FONT)

        # add mark and timestamp to black bar
        mark = webcam.get('dbc_mark', '')
        pen.text((3,  height + 14), mark, fill="white", anchor='ls', font=FONT)

        # Return image as byte array
        buffer = io.BytesIO()
        stamped.save(buffer, format="JPEG")
        buffer.seek(0)
        return buffer.read()

    except Exception as e:
        logging.exception(f"Error processing image from camera: {e}")
        return None

def blank_out_image(webcam: any, image_data: bytes, tz: str, timestamp: str) -> bytes:
    try:
        if image_data is None:
            return None

        raw = Image.open(io.BytesIO(image_data))
        width, height = raw.size
        if width > 800:
            ratio = 800 / width
            width = 800
            height = floor(height * ratio)
            raw = raw.resize((width, height))

        stamped = Image.new('RGB', (width, height + 18))
        pen = ImageDraw.Draw(stamped)

        message = webcam.get('message', {}).get('long') or ""
        wrapped = wrap_text(
        text=message,
        width=min(width - 40, 500),
        initial_indent="",
        subsequent_indent="",
        preserve_paragraphs=False
        )
        bbox = pen.multiline_textbbox((0, 0), wrapped, font=FONT_LARGE)
        x = (width - bbox[2]) / 2
        pen.multiline_text((x, 20), wrapped, fill="white", align='center',
                               font=FONT_LARGE)
        pen.polygon(((0, height), (width, height),
                         (width, height + 18), (0, height + 18)),
                        fill="red")

        # add mark and timestamp to black bar
        mark = webcam.get('dbc_mark', '')
        pen.text((3,  height + 14), mark, fill="white", anchor='ls', font=FONT)

        # Return image as byte array
        buffer = io.BytesIO()
        stamped.save(buffer, format="JPEG")
        buffer.seek(0)
        return buffer.read()

    except Exception as e:
        logging.exception(f"Error processing image from camera: {e}")
        return None


def save_original_image_to_pvc(camera_id: str, image_bytes: bytes):
    # Save original image to PVC, can be overwritten each time
    save_dir = os.path.join(PVC_ORIGINAL_PATH)
    os.makedirs(save_dir, exist_ok=True)
    filename = f"{camera_id}.jpg"

    filepath = os.path.join(save_dir, filename)
    try:
        with open(filepath, "wb") as f:
            f.write(image_bytes)
    except Exception as e:
        logging.exception(f"Error saving original image to PVC {filepath}: {e}")
    logger.info(f"Original image saved to PVC at {filepath}")

def save_watermarked_image_to_pvc(camera_id: str, image_bytes: bytes, timestamp: str, is_on: bool):
    os.makedirs(os.path.dirname(f'{PVC_WATERMARKED_PATH}'), exist_ok=True)

    save_dir = os.path.join(PVC_WATERMARKED_PATH, camera_id)
    os.makedirs(save_dir, exist_ok=True)
    filename = f"{timestamp}.jpg"
    filepath = os.path.join(save_dir, filename)

    try:
        with open(filepath, "wb") as f:
            f.write(image_bytes)
        if is_on:
            logger.info(f"Watermarked image saved to PVC at {filepath}")
        else:
            logger.info(f"Blank out image saved to PVC at {filepath}")
    except Exception as e:
        logging.exception(f"Error saving image to PVC {filepath}: {e}")


def save_watermarked_image_to_drivebc_pvc(camera_id: str, image_bytes: bytes, is_on: bool):
    save_dir = DRIVEBC_PVC_WATERMARKED_PATH
    backup_dir = os.path.join(save_dir, "backup")

    os.makedirs(save_dir, exist_ok=True)
    os.makedirs(backup_dir, exist_ok=True)

    filename = f"{camera_id}.jpg"
    filepath = os.path.join(save_dir, filename)

    try:
        # Save the new image
        with open(filepath, "wb") as f:
            f.write(image_bytes)

        if is_on:
            logger.info(f"Watermarked image saved to DriveBC PVC at {filepath}")

    except Exception as e:
        logging.exception(f"Error saving image to DriveBC PVC {filepath}: {e}")

def delete_watermarked_image_from_pvc(camera_id: str):
    save_dir = os.path.join(PVC_WATERMARKED_PATH, camera_id)

    if not os.path.exists(save_dir):
        logger.warning(f"Directory does not exist: {save_dir}")
        return

    try:
        for filename in os.listdir(save_dir):
            filepath = os.path.join(save_dir, filename)
            if os.path.isfile(filepath):
                os.remove(filepath)
    except Exception as e:
        logging.exception(f"Error deleting watermarked images from PVC {save_dir}: {e}")

async def get_images_within(camera_id: str, hours: int = 720) -> list:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    index_db = await load_index_from_db()
    results = [
        ImageIndex(**entry) for entry in index_db
        if entry["camera_id"] == camera_id and entry["timestamp"] >= cutoff
    ]

    return results

def generate_local_timestamp(db_data: list, camera_id: str, timestamp: str):
    webcams = [cam for cam in db_data if cam['id'] == int(camera_id)]
    webcam = webcams[0] if webcams else None
    tz = get_timezone(webcam) if webcam else DEFAULT_TIMEZONE
    # Parse it as UTC datetime
    utc_dt = datetime.strptime(timestamp, "%Y%m%d%H%M%S%f")
    utc_dt = utc_dt.replace(tzinfo=ZoneInfo("UTC"))
    # Convert to local time
    local_dt = utc_dt.astimezone(ZoneInfo(tz))
    # Format back to string
    timestamp = local_dt.strftime("%Y%m%d%H%M%S%f")
    return timestamp

@sync_to_async
@db_retry
def insert_image_index(camera_id, timestamp):
    ImageIndex.objects.create(
        camera_id=camera_id,
        timestamp=timestamp,
    )

@sync_to_async
@db_retry
def update_webcam(camera_id, timestamp, webcam):
    region = webcam.get('cam_locations_region', '')
    region_obj = Region.objects.using("mssql").filter(id=region).first()
    region_number = region_obj.seq if region_obj else None
    region_name = region_obj.name if region_obj else ''
    cam_locations_geo_latitude = webcam.get('cam_locations_geo_latitude', None)
    cam_locations_geo_longitude = webcam.get('cam_locations_geo_longitude', None)

    geometry = None
    if cam_locations_geo_latitude and cam_locations_geo_longitude:
        try:
            geometry = Point(float(cam_locations_geo_longitude), float(cam_locations_geo_latitude))
        except (ValueError, TypeError):
            geometry = None

    elevation = webcam.get('cam_locations_elevation', None)
    raw_hw = webcam.get("cam_locations_highway") or ""
    parts = raw_hw.split("_", 1)
    highway_number = parts[0]
    highway_description = parts[1] if len(parts) > 1 else ""
    highway_id = (
    f"{highway_number}_{highway_description}"
        if highway_description
        else highway_number
    )

    region_id = region_obj.id if region_obj else None
    highway_group = RegionHighway.objects.using("mssql").filter(
        highway_id=highway_id,
        region_id=region_id
    ).first().seq if region_id else None

    time_now_utc = timestamp.strftime("%Y%m%d%H%M%S%f")[:-3]
    camera_status = calculate_camera_status(camera_id, time_now_utc)


    camera, _ = Webcam.objects.update_or_create(
        id=camera_id,
        defaults={
            "name": f"{webcam.get('cam_internet_name', '')}",
            "caption": f"{webcam.get('cam_internet_caption', '')}",
            "region": region_number,
            "region_name": f"{region_name}",
            "highway": highway_number,
            "highway_description": highway_description,
            "highway_group": highway_group,
            "highway_cam_order": f"{webcam.get('seq', 0)}",
            "location": geometry,
            "orientation": webcam.get('cam_locations_orientation', ''),
            "elevation": elevation,
            "dbc_mark": webcam.get('dbc_mark', ''),
            "update_period_mean": camera_status["mean_interval"],
            "update_period_stddev": camera_status["stddev_interval"],
            "marked_stale": camera_status["stale"],
            "marked_delayed": camera_status["delayed"],
            "https_cam": True,
            "is_on": webcam.get('is_on'),
            "last_update_modified": timestamp,
            "last_update_attempt": timestamp,
        }
    )
    group_id = Webcam.objects.filter(location=camera.location).order_by('id').first().id
    camera.group_id = group_id
    camera.save()


@sync_to_async
@db_retry
def delete_offline_webcam_records(camera_id):
    ImageIndex.objects.filter(camera_id=camera_id).delete()


@db_retry
def _get_latest_image(camera_id):
    return ImageIndex.objects.filter(camera_id=camera_id).order_by('-id').first()


@db_retry
def _get_webcam(camera_id):
    return Webcam.objects.filter(id=camera_id).first()


def push_to_s3(image_bytes: bytes, camera_id: str, is_original: bool, timestamp: str):
    """
    Pushes the image bytes to S3 using a presigned URL.
    """
    if image_bytes is None or not S3_UPLOAD_ENABLED:
        return
    key = f"webcams/originals/{camera_id}.jpg" if is_original else f"webcams/timelapse/{camera_id}/{timestamp}.jpg"
    # Generate presigned PUT URL (signed for simple PUT)
    url = s3_client.generate_presigned_url(
        'put_object',
        Params={'Bucket': S3_BUCKET, 'Key': key, 'ContentType': 'image/jpeg'},
        ExpiresIn=300,
        HttpMethod='PUT'
    )

    # Upload with requests — a single PUT with Content-Length (no aws-chunked)
    if not is_original:
        resp = requests.put(
            url,
            data=image_bytes,
            headers={
                'Content-Type': 'image/jpeg',
                'Content-Length': str(len(image_bytes))
            },
            timeout=30
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f's3 upload failed: {resp.status_code} {resp.text}')
        else:
            if not is_original:
                logger.info(f"Watermarked image saved to s3 at {key}")
            else:
                logger.info(f"Original image saved to s3 at {key}")

async def is_camera_pushed_too_soon(camera_id: str, timestamp: str):
    image = await sync_to_async(_get_latest_image)(camera_id)
    if not image:
        return False
    last_modified = image.timestamp
    dt_last_modified_str = last_modified.isoformat(sep=" ")
    dt_last_modified = datetime.fromisoformat(dt_last_modified_str)
    # convert to seconds
    millis_last_modified = int(dt_last_modified.timestamp())

    # parse pushed in timestamp
    dt_pushed_in = datetime.strptime(timestamp, "%Y%m%d%H%M%S%f")
    dt_pushed_in_utc = dt_pushed_in.astimezone(ZoneInfo("UTC"))

    # convert to seconds
    millis_pushed_in = int(dt_pushed_in_utc.timestamp())
    diff = millis_pushed_in - millis_last_modified
    shred_interval = int(os.getenv("SECONDS_BETWEEN_IMAGE_UPLOADS"))
    if diff < shred_interval:
        return True
    return False

async def refresh_camera_cache(camera_id: str):
    """
    Periodically refresh the cached camera metadata so status fields (e.g., is_on)
    stay in sync without restarting the consumer.
    """
    global db_data, last_camera_refresh
    now = time.time()
    last_refresh = last_camera_refresh.get(camera_id, 0)
    if now - last_refresh < CAMERA_CACHE_REFRESH_SECONDS:
        return

    try:
        rows = await sync_to_async(db_retry(get_all_from_db))(camera_id)
        refreshed = process_camera_rows(rows)
        if refreshed:
            existing = [cam for cam in db_data if cam['id'] != int(camera_id)]
            db_data = existing + refreshed
            last_camera_refresh[camera_id] = now
            logger.info(f"Refreshed camera metadata cache for camera {camera_id}.")
    except (OperationalError, InterfaceError):
        # Let DB outages propagate so the message is requeued, not dropped
        raise
    except Exception as e:
        logger.warning(f"Failed to refresh camera metadata cache: {e}")

async def handle_image_message(camera_id: str, body: bytes, timestamp: str, camera_status: dict):
    await refresh_camera_cache(camera_id)
    # timestamp is in local time
    webcams = [cam for cam in db_data if cam['id'] == int(camera_id)]
    webcam = webcams[0] if webcams else None

    if webcam is None:
        logger.warning(f"Camera {camera_id} not found in camera metadata cache, skipping.")
        return

    camera_pushed_too_soon = await is_camera_pushed_too_soon(camera_id, timestamp)
    if camera_pushed_too_soon:
        logger.warning(f"Camera {camera_id} pushed too soon, skipping.")
        return

    tz = get_timezone(webcam)
    naive_dt = datetime.strptime(timestamp, "%Y%m%d%H%M%S%f")
    local_dt = naive_dt.replace(tzinfo=ZoneInfo(tz))
    utc_dt = local_dt.astimezone(ZoneInfo("UTC"))
    utc_timestamp_str = utc_dt.strftime("%Y%m%d%H%M%S")
    save_original_image_to_pvc(camera_id, body)
    push_to_s3(body, camera_id, True, utc_timestamp_str)

    image_invalid = not verify_image(body, camera_id)
    if image_invalid:
        logger.warning(f"Image from camera {camera_id} is invalid after watermarking. Skipping save and DB insert.")
        return

    watermarked_image_bytes = None
    blank_out_image_bytes = None
    watermarked_image_bytes = watermark(webcam, body, tz, timestamp)
    # webcam is_on comes from Webcam SQL db
    if webcam.get('is_on'):
        if watermarked_image_bytes is None:
            logger.warning(f"Watermarking failed for camera {camera_id}. Skipping save and DB insert.")
            return
    else:
        blank_out_image_bytes = blank_out_image(webcam, body, tz, timestamp)
        if blank_out_image_bytes is None:
            logger.warning(f"Watermarking failed for camera {camera_id}. Skipping save and DB insert.")
            return

    if webcam.get('is_on'):
        # Save watermarked images to PVC with timestamp for replay the day
        save_watermarked_image_to_pvc(camera_id, watermarked_image_bytes, utc_timestamp_str, webcam.get('is_on'))
        # Save watermarked image to drivebc PVC for display
        save_watermarked_image_to_drivebc_pvc(camera_id, watermarked_image_bytes, webcam.get('is_on'))
        # Save watermarked images to S3 with timestamp
        push_to_s3(watermarked_image_bytes, camera_id, False, utc_timestamp_str)
        # Insert record into DB
        await insert_image_index(
            camera_id,
            utc_dt
        )

    else:
        # Save blank out image to drivebc PVC for accessing image directly, not from frontend
        save_watermarked_image_to_drivebc_pvc(camera_id, blank_out_image_bytes, webcam.get('is_on'))
        # Save watermarked images to S3 with timestamp
        push_to_s3(watermarked_image_bytes, camera_id, False, utc_timestamp_str)

    existing_webcam = await sync_to_async(_get_webcam)(camera_id)
    if not existing_webcam:
        return

    should_update = False
    for field in CAMERA_DIFF_FIELDS:
        source_field = CAMERA_FIELD_MAPPING.get(field, field)
        webcam_value = getattr(existing_webcam, field)
        if field in ['marked_stale', 'marked_delayed', 'update_period_mean', 'update_period_stddev']:
            source_value = camera_status[source_field]
        else:
            source_value = webcam.get(source_field)

        if webcam_value != source_value:
            should_update = True
            break

    if not should_update:
        return

    await update_webcam(
        camera_id,
        utc_dt,
        webcam
    )


def verify_image(image_data: bytes, camera_id: str) -> bool:
    # Validate image first
    try:
        with Image.open(io.BytesIO(image_data)) as img:
            img.verify()
        return True
    except Exception as e:
        logger.warning(f"Invalid image for camera {camera_id}: {e}")
        return False


@dataclass
class ConnectionMetrics:
    connect_time: float
    last_activity: float
    reconnect_count: int = 0
    messages_processed: int = 0
