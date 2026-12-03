// React
import React, { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';

// Redux
import { useSelector, useDispatch } from 'react-redux';
import { memoize } from 'proxy-memoize';
import { pushFavCam, removeFavCam, updatePendingAction } from '../../../slices/userSlice';

// Navigation
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';

// External imports
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faVideoSlash,
  faStar,
  faCircleInfo,
  faXmark,
  faArrowsRotate,
  faHourglassClock,
  faWarning,
  faBackwardStep,
  faForwardStep,
  faPause,
  faPlay,
  faArrowRightToLine,
  faArrowLeftToLine,
  faArrowLeft,
} from '@fortawesome/pro-solid-svg-icons';
import { faStar as faStarOutline, faMountain } from '@fortawesome/pro-regular-svg-icons';
import { useMediaQuery } from "@uidotdev/usehooks";
import Button from 'react-bootstrap/Button';
import Form from 'react-bootstrap/Form';
import ImageGallery from 'react-image-gallery';
import RangeSlider from 'react-bootstrap-range-slider';
import parse from 'html-react-parser';
import Skeleton from 'react-loading-skeleton';

// Internal imports
import { AlertContext, AuthContext } from '../../../App';
import {
  addFavoriteCamera,
  deleteFavoriteCamera,
  getCameras,
  getInitialCameraIndex,
  getWebcamReplay,
} from "../../data/webcams";
import { formatDateTime } from '../../data/date';
import trackEvent from '../../shared/TrackEvent';
import ShareURLButton from '../../shared/ShareURLButton';
import PollingComponent from '../../shared/PollingComponent';
import { resetSeoMetadata, setMapFeatureSeoMetadata } from '../../shared/seo';
import NearbyWeathers from '../../cameras/nearbyweathers/NearbyWeathers';
import CameraOrientations from '../../cameras/directions/CameraOrientations';
import { API_HOST, REPLAY_THE_DAY } from '../../../env';
import {
  DESKTOP_PANEL_WIDTH,
  EXPANDED_CAMERA_RECENTER_MIN_WIDTH,
  getExpandedCameraPanelWidth,
  getPanelAnchorXFraction,
  setZoomPanAnchored,
} from '../helpers';

// Styling
import './CamPanel.scss';
import 'react-loading-skeleton/dist/skeleton.css';
import 'react-bootstrap-range-slider/dist/react-bootstrap-range-slider.css';
import 'react-image-gallery/styles/image-gallery.css';


// Main component
export default function CamPanel(props) {
  /* Setup */
  // Misc
  const smallScreen = useMediaQuery('only screen and (max-width: 575px)');
  // Side panel (desktop) vs mobile drawer — match Map.jsx breakpoint
  const largeScreen = useMediaQuery('only screen and (min-width: 768px)');
  const reduceMotion = useMediaQuery('(prefers-reduced-motion: reduce)');

  // Props
  const { camFeature, showRouteObjs, fromCameraList, mapRef, mapView, onExpandedChange } = props;
  const newCam = camFeature.id ? camFeature : camFeature.getProperties();

  // Context
  const { authContext, setAuthContext } = useContext(AuthContext);
  const { setAlertMessage } = useContext(AlertContext);

  // Navigation
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const isCameraDetailsPath = /^\/cameras\/[^/]+/.test(location.pathname);

  const syncCameraUrl = (camId, index, sourceCam) => {
    const newParams = new URLSearchParams(searchParams);
    newParams.set('camIndex', index);
    newParams.delete('display_category');

    const pathMatch = location.pathname.match(/^\/cameras\/([^/]+)/);
    const pathId = pathMatch?.[1];
    const belongsToDetailsPath = !!pathId && (
      String(camId) === String(pathId) ||
      String(sourceCam?.id) === String(pathId) ||
      !!sourceCam?.camGroup?.some(cam => String(cam.id) === String(pathId))
    );

    // Keep camera details url only while viewing that camera (or its group). Map clicks on a different camera fall back to the normal map query URL.
    if (belongsToDetailsPath) {
      newParams.delete('type');
      newParams.delete('id');
      navigate(
        { pathname: `/cameras/${camId}`, search: `?${newParams.toString()}` },
        { replace: true, state: location.state },
      );
      return;
    }

    newParams.set('type', 'camera');
    newParams.set('id', camId);

    if (pathId) {
      navigate(
        { pathname: '/', search: `?${newParams.toString()}` },
        { replace: true },
      );
    } else {
      setSearchParams(newParams, { replace: true });
    }
  };

  // Redux
  const dispatch = useDispatch();
  const { favCams } = useSelector(useCallback(memoize(state => ({
    favCams: state.user.favCams
  }))));

  // Refs
  const isInitialMount = useRef(true);
  const isFirstCamFeature = useRef(true);
  const camPanelRef = useRef(null);
  const rootCamRef = useRef(newCam);
  const imageRef = useRef(null);
  const viewedCamera = useRef({ id: newCam.id, last_update_modified: newCam.last_update_modified });
  const refImg = useRef(null);

  // States
  const [camera, setCamera] = useState(newCam);
  const [camIndex, setCamIndex] = useState(0);
  const [show, setShow] = useState(true);
  const [isUpdated, setIsUpdated] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [nextUpdate, setNextUpdate] = useState(null);
  const [replay, setReplay] = useState(false);
  const [replayImages, setReplayImages] = useState([]);
  const [hasImageEnded, setHasImageEnded] = useState(false);
  const [expanded, setExpanded] = useState(fromCameraList && largeScreen);
  const autoExpanded = useRef(false);
  // Drawer is used when !largeScreen in Map
  const [inDrawer, setInDrawer] = useState(!largeScreen);

  // Recenter the active camera in the visible map area beside the (expanded/collapsed) panel
  const recenterCameraBesidePanel = useCallback((panelExpanded) => {
    if (!mapRef?.current || !mapView?.current || !camFeature?.getGeometry) {
      return;
    }

    let geometry = camFeature.getGeometry();
    if (geometry.getType() !== 'Point' && camFeature.getProperties()?.altFeature) {
      geometry = camFeature.getProperties().altFeature.getGeometry();
    }

    const coords = geometry?.flatCoordinates;
    if (!coords) {
      return;
    }

    const mapWidth = mapRef.current.getSize()?.[0] ?? 0;
    const panelWidth = panelExpanded
      ? getExpandedCameraPanelWidth(mapWidth)
      : DESKTOP_PANEL_WIDTH;
    const anchorXFraction = getPanelAnchorXFraction(mapWidth, panelWidth);

    setZoomPanAnchored(
      mapRef,
      mapView,
      mapView.current.getZoom(),
      coords,
      anchorXFraction,
      0.5,
    );
  }, [camFeature, mapRef, mapView]);

  // Keep Map.jsx in sync so left-side clicks recenter for the expanded width
  useEffect(() => {
    onExpandedChange?.(largeScreen && expanded);
    return () => onExpandedChange?.(false);
  }, [largeScreen, expanded, onExpandedChange]);

  // Effects
  useEffect(() => {
    if (!largeScreen) {
      setExpanded(false);
      return;
    }

    if (fromCameraList && !autoExpanded.current) {
      setExpanded(true);
      autoExpanded.current = true;
      // Panel opens already expanded — recenter for the wider panel
      recenterCameraBesidePanel(true);
    }
  }, [largeScreen, fromCameraList, recenterCameraBesidePanel]);

  // Expand/minimize: slide the panel edge and glide each block from its old spot to its new one
  const beforeToggleRef = useRef(null);
  const finishResizeRef = useRef(null);
  const toggleExpanded = () => {
    finishResizeRef.current?.();
    const root = camPanelRef.current;
    const sidePanel = root?.closest('.side-panel');
    beforeToggleRef.current = sidePanel && {
      width: sidePanel.offsetWidth,
      blocks: [...root.querySelectorAll(
        '.expand-panel, .share-url, .popup__content__title, .next-update, .popup__content > .favourite-btn, ' +
        '.image-wrap, .camera-thumbnail, .camera-details__description, .nearby-weathers-container'
      )].map(el => [el, el.getBoundingClientRect()]),
    };
    const next = !expanded;
    setExpanded(next);
    // Below 1078px the expanded panel fills the map — no room worth recentering into
    const mapWidth = mapRef?.current?.getSize()?.[0] ?? 0;
    if (mapWidth >= EXPANDED_CAMERA_RECENTER_MIN_WIDTH) {
      recenterCameraBesidePanel(next);
    }
  };

  useLayoutEffect(() => {
    const before = beforeToggleRef.current;
    beforeToggleRef.current = null;
    const root = camPanelRef.current;
    const sidePanel = root?.closest('.side-panel');
    const content = root?.querySelector(':scope > .popup__content');
    if (!before || !sidePanel || !content || reduceMotion) return;

    const options = { duration: 250, easing: 'ease-in-out' };
    const scrollTop = content.scrollTop;
    const blocks = before.blocks
      .filter(([el]) => el.isConnected)
      .map(([el, from]) => [el, from, el.getBoundingClientRect()]);

    // Minimizing narrows the scroll area at once, which would cut off blocks still gliding in from the right,
    // so open its right edge only; the panel edge still clips
    const shrinking = sidePanel.offsetWidth < before.width;
    if (shrinking) {
      // Keep the scrollbar's width as padding so the content doesn't widen while it's gone
      const scrollbarWidth = content.offsetWidth - content.clientWidth;
      content.style.paddingRight = `${parseFloat(getComputedStyle(content).paddingRight) + scrollbarWidth}px`;
      content.style.overflow = 'visible';
      content.style.clipPath = 'inset(0 -100vw 0 0)';
    }

    // Wrappers like the thumbnail carousel would hide blocks while they travel
    const unclipped = new Set();
    blocks.forEach(([el]) => {
      for (let node = el.parentElement; node && node !== content && node !== root; node = node.parentElement) {
        if (getComputedStyle(node).overflow !== 'visible') unclipped.add(node);
      }
    });
    unclipped.forEach(node => { node.style.overflow = 'visible'; });

    // Thumbnails and nearby weather cross the image and details on the way; pass under them, not over
    const raised = blocks.map(([el]) => el).filter(el => el.matches('.image-wrap, .camera-details__description'));
    const panelBackground = getComputedStyle(sidePanel).backgroundColor;
    raised.forEach(el => {
      el.style.position = 'relative';
      el.style.zIndex = '1';
      // The details card is see-through; the image covers itself
      if (!el.matches('.image-wrap')) el.style.backgroundColor = panelBackground;
    });

    // min-width, not width: the side panel is sized by its content, which overflow: hidden would drop
    const animations = [sidePanel.animate([
      { minWidth: `${before.width}px`, maxWidth: `${before.width}px`, overflow: 'hidden' },
      { minWidth: `${sidePanel.offsetWidth}px`, maxWidth: `${sidePanel.offsetWidth}px`, overflow: 'hidden' },
    ], options)];

    const glide = { ...options, fill: 'forwards' };
    blocks.forEach(([el, from, to]) => {
      // Without its scroll, content sits lower by scrollTop, so hold it up by that much
      const shift = shrinking && content.contains(el) ? scrollTop : 0;
      // Cards change their real width so text rewraps instead of stretching; min/max so flex items obey too
      const resizes = el.matches('.camera-thumbnail, .camera-details__description, .nearby-weathers-container');
      const width = px => (resizes ? { minWidth: px, maxWidth: px } : {});
      animations.push(el.animate([
        { transform: `translate(${from.left - to.left}px, ${from.top - to.top - shift}px)`, ...width(`${from.width}px`) },
        { transform: `translateY(${-shift}px)`, ...width(`${to.width}px`) },
      ], glide));

      if (!el.matches('.image-wrap')) return;

      // Scale the photo only; its pills keep their size and ride along with the photo's corner
      const scale = from.width / to.width;
      // No img in error/placeholder states
      const img = el.querySelector('img');
      if (img) {
        animations.push(img.animate([
          { transformOrigin: 'top left', transform: `scale(${scale})` },
          { transformOrigin: 'top left', transform: 'none' },
        ], glide));
      }
      el.querySelectorAll('.card-pill').forEach(pill => {
        // Hidden pills have no offsetParent
        const parent = pill.offsetParent;
        if (!parent) return;
        const rightGap = parent.clientWidth - pill.offsetLeft - pill.offsetWidth;
        const bottomGap = parent.clientHeight - pill.offsetTop - pill.offsetHeight;
        const dx = rightGap < pill.offsetLeft ? (scale - 1) * to.width : 0;
        const dy = bottomGap < pill.offsetTop ? (scale - 1) * to.height : 0;
        animations.push(pill.animate([
          { transform: `translate(${dx}px, ${dy}px)` },
          { transform: 'none' },
        ], glide));
      });
    });

    const finish = () => {
      finishResizeRef.current = null;
      content.style.overflow = '';
      content.style.clipPath = '';
      content.style.paddingRight = '';
      unclipped.forEach(node => { node.style.overflow = ''; });
      raised.forEach(el => {
        el.style.position = '';
        el.style.zIndex = '';
        el.style.backgroundColor = '';
      });
      content.scrollTop = scrollTop;
      animations.forEach(animation => animation.cancel());
    };
    finishResizeRef.current = finish;
    animations[0].finished.then(finish, () => {});
  }, [expanded]);

  useEffect(() => {
    if (!camPanelRef.current) {
      return;
    }

    setInDrawer(!!camPanelRef.current.closest(
      '.drawer-content, .vladyoslav-drawer-draggable, [class*="vladyoslav-drawer-draggable"]'
    ));
  }, [camFeature, largeScreen]);

  // Effects
  useEffect(() => {
    const newCam = camFeature.id ? camFeature : camFeature.getProperties();
    rootCamRef.current = newCam;

    let initialIndex = 0;
    if (isFirstCamFeature.current) {
      const urlIndex = searchParams.get("camIndex");
      const pathId = location.pathname.match(/^\/cameras\/([^/]+)/)?.[1];
      initialIndex = getInitialCameraIndex(newCam.camGroup, pathId, urlIndex);
      isFirstCamFeature.current = false;
    }

    const displayCam = newCam.camGroup?.[initialIndex] || newCam;
    setCamera(displayCam);
    viewedCamera.current = { id: displayCam.id, last_update_modified: displayCam.last_update_modified };
    setCamIndex(initialIndex);
    syncCameraUrl(displayCam.id, initialIndex, newCam);
    setIsUpdated(false);
    setIsLoading(false);
    setReplay(false);
    setReplayImages([]);
    pauseReplay();
    setNextUpdate(formatNextUpdate(displayCam));

  }, [camFeature]);

  useEffect(() => {
    setNextUpdate(formatNextUpdate(camera));
  }, [camera]);

  useEffect(() => {
    if (!camera?.id) {
      return;
    }

    setMapFeatureSeoMetadata('cameras', camera);
    return resetSeoMetadata;
  }, [camera, location.pathname, location.search]);

  useEffect(() => {
    if (camera) {
      void loadReplay(camera);
    }
  }, [camera?.id]);

  useEffect(() => {
    if (isInitialMount.current) {
      isInitialMount.current = false;
      return;
    }

    // Update the displayed camera based on the new index
    if (rootCamRef.current.camGroup?.[camIndex]) {
      const nextCam = rootCamRef.current.camGroup[camIndex];
      setCamera(nextCam);
      viewedCamera.current = { id: nextCam.id, last_update_modified: nextCam.last_update_modified };
      syncCameraUrl(nextCam.id, camIndex, rootCamRef.current);
    }
  }, [camIndex]);

  /* Helpers */
  const calculateNextUpdateTime = (cam) => {
    const lastUpdateTime = new Date(cam.last_update_modified);
    const nextUpdateTime = new Date(lastUpdateTime.getTime() + cam.update_period_mean * 1000);
    const currentTimePlusUpdatePeriod = new Date(Date.now() + cam.update_period_mean * 1000);
    return nextUpdateTime < new Date() ? currentTimePlusUpdatePeriod : nextUpdateTime;
  };

  const formatNextUpdate = (cam) => {
    if (!cam?.last_update_modified || !cam?.update_period_mean) {
      return null;
    }

    return formatDateTime(calculateNextUpdateTime(cam), {
      hour: 'numeric',
      minute: 'numeric',
      timeZoneName: 'short',
    });
  };

  const pauseReplay = () => {
    const pauseIcon = document.querySelectorAll(".popup--camera .fa-pause");
    if (pauseIcon.length > 0) {
      pauseIcon[0].parentElement.click();
    }
  };

  const shouldRenderReplay = (cam = camera) => {
    if (!cam?.last_update_modified) {
      return false;
    }

    const lastUpdatedDate = Date.parse(cam.last_update_modified);
    const oneDayAgo = Date.now() - 1 * 24 * 60 * 60 * 1000;

    return cam.is_on && lastUpdatedDate > oneDayAgo;
  };

  const loadReplay = async (cam) => {
    if (!shouldRenderReplay(cam)) {
      return;
    }

    try {
      const replayImageList = await getWebcamReplay(cam);

      // ignore stale response if camera switched mid-fetch
      if (viewedCamera.current?.id !== cam.id) {
        return;
      }

      if (!Array.isArray(replayImageList)) {
        throw new TypeError('Replay response was not a list of images');
      }

      const images = replayImageList.map(url => {
        if (cam.https_cam) {
          return { original: `${window.location.origin}/images/replaytheday/${cam.id}/${url}.jpg` };
        }
        return { original: `${REPLAY_THE_DAY}${cam.id}/${url}.jpg` };
      });

      if (shouldRenderReplay(cam)) {
        setReplayImages(images);
      }
    } catch (error) {
      console.error('Error loading camera replay:', error);

      // ignore error if camera switched mid-fetch
      if (viewedCamera.current?.id === cam.id) {
        setReplayImages([]);
      }
    }
  };

  const toggleReplay = () => {
    setReplay(!replay);
  };

  const handleImageSlide = (index) => {
    setHasImageEnded(index === replayImages.length - 1);
  };

  const play = () => {
    replayImages.forEach(img => {
      const cachedImage = new Image();
      cachedImage.src = img.original;
      void cachedImage.decode();
    });

    if (hasImageEnded) {
      refImg.current.slideToIndex(0);
    }
  };

  const customControls = () => {
    return (
      refImg.current && (
        <div className="range-slider-container">
          <RangeSlider
            value={refImg.current.getCurrentIndex()}
            max={replayImages.length}
            tooltip="off"
            onChange={e =>
              refImg.current.slideToIndex(Number.parseInt(e.target.value, 10))
            }
          />
        </div>
      )
    );
  };

  const customLeftNav = (onClick, disabled) => {
    return (
      <div className="replay-control replay-control--backward">
        <Button
          className="replay-btn replay-backward"
          onClick={onClick}
          disabled={disabled}
          aria-label="rewind">
          <FontAwesomeIcon icon={faBackwardStep} />
        </Button>
      </div>
    );
  };

  const customPlayPause = (onClick, isPlaying) => {
    return (
      <div className="replay-control replay-control--play">
        <Button
          className="replay-btn replay-play"
          onClick={onClick}
          isPlaying={isPlaying}
          aria-label={isPlaying ? 'pause' : 'play'}>
          {isPlaying ? (
            <FontAwesomeIcon icon={faPause} />
          ) : (
            <FontAwesomeIcon icon={faPlay} />
          )}
        </Button>
      </div>
    );
  };

  const customRightNav = (onClick, disabled) => {
    return (
      <div className="replay-control replay-control--forward">
        <Button
          className="replay-btn replay-forward"
          onClick={onClick}
          disabled={disabled}
          aria-label="fastforward">
          <FontAwesomeIcon icon={faForwardStep} />
        </Button>
      </div>
    );
  };

  const toggleAuthModal = (action) => {
    setAuthContext((prior) => {
      if (!prior.showingModal) {
        return { ...prior, showingModal: true, action };
      }
      return prior;
    })
  };

  const updateCameraImage = (cam) => {
    setIsUpdated(true);
    setIsLoading(true);
    setShow(true);

    if (imageRef.current) {
      imageRef.current.src = `${cam.links.imageDisplay}?ts=${new Date(cam.last_update_modified).getTime()}`;
    }
  };

  const updateCamera = () => {
    rootCamRef.current.camGroup.forEach((cam, ii) => {
      getCameras(
        null,
        `${API_HOST}/api/webcams/${cam.id}/`,

      ).then((update) => {
        if (update.last_update_modified !== cam.last_update_modified) {
          // using data attribute avoids lexical binding of camIndex state that
          // locks it at the initial value
          const currentCamIndex = camPanelRef.current.dataset.current;
          update.camGroup = rootCamRef.current.camGroup;
          rootCamRef.current.camGroup[ii] = update;
          if (ii == currentCamIndex) {
            setCamera(rootCamRef.current.camGroup[ii]);
            updateCameraImage(update);
            viewedCamera.current.last_update_modified = update.last_update_modified;
          }
        }
      }).catch(error => console.log(error));
    })
  }

  const loadCamDetails = (camData) => {
    if (viewedCamera.current && viewedCamera.current.id === camData.id) {
      return;
    }

    setIsUpdated(false);
    setIsLoading(false);
    setReplay(false);
    setShow(true);
    pauseReplay();
    viewedCamera.current = { id: camData.id, last_update_modified: camData.last_update_modified };

    const index = rootCamRef.current.camGroup?.findIndex(cam => cam.id === camData.id);
    if (index >= 0) {
      setCamIndex(index);
    }

    setCamera(camData);
    trackEvent('click', 'map', 'camera', camData.name);
  };

  /* Handlers */
  function handleChildClick(e) {
    e.stopPropagation();
    const nextFocusSelector = show
      ? '.popup--camera .banner-close'
      : '.popup--camera .card-pill';
    setShow(!show);
    setTimeout(() => document.querySelector(nextFocusSelector)?.focus(), 0);
  }

  const favoriteHandler = () => {
    // User logged in, default handler
    if (favCams && authContext.loginStateKnown && authContext.username) {
      if (favCams.includes(camera.id)) {
        deleteFavoriteCamera(camera.id, dispatch, removeFavCam);
        setAlertMessage(<p>Removed from <a href="/my-cameras">My cameras</a></p>);

      } else {
        addFavoriteCamera(camera.id, dispatch, pushFavCam);
        setAlertMessage(<p>Saved to <a href="/my-cameras">My cameras</a></p>);
      }

    // User not logged in, save pending action and open login modal
    } else {
      toggleAuthModal('Sign in');
      dispatch(updatePendingAction({
        action: 'pushFavCam',
        payload: camera.id,
      }));
    }
  }

  /* Rendering */
  const loading = isLoading ? 'loading' : '';
  const stale = camera?.marked_stale ? 'stale' : '';
  const delayed = camera?.marked_delayed ? 'delayed' : '';
  const unavailable = camera?.is_on ? '' : 'unavailable';
  const updated = isUpdated ? 'updated' : '';
  const isExpanded = largeScreen && expanded;
  const expandPanelAriaLabel = isExpanded ? 'Collapse panel' : 'Expand panel';
  const imageExpandAriaLabel = (largeScreen && !replay) ? expandPanelAriaLabel : undefined;
  const bannerVisible = !replay && !isLoading && !show && !unavailable && (
    (!!stale && !!delayed) ||
    (!!stale && !delayed) ||
    (!stale && !delayed && !!updated)
  );

  // Main component
  return (
    <div className={`popup popup--camera${isExpanded ? ' expanded' : ''}`} ref={camPanelRef} data-current={camIndex}>
      <div className={`popup__title ${showRouteObjs && !smallScreen ? 'from-route-objs' : ''}`}>
        <div className="popup__title__name">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <rect x="1" y="1" width="22" height="22" rx="11" fill="white"/>
            <rect x="1" y="1" width="22" height="22" rx="11" stroke="#255A90" strokeWidth="2"/>
            <path d="M6 9.125C6 8.37305 6.60156 7.75 7.375 7.75H12.875C13.627 7.75 14.25 8.37305 14.25 9.125V14.625C14.25 15.3984 13.627 16 12.875 16H7.375C6.60156 16 6 15.3984 6 14.625V9.125ZM18.0098 8.52344C18.2246 8.65234 18.375 8.88867 18.375 9.125V14.625C18.375 14.8828 18.2246 15.1191 18.0098 15.248C17.7734 15.3555 17.5156 15.3555 17.3008 15.2051L15.2383 13.8301L14.9375 13.6367V13.25V10.5V10.1348L15.2383 9.94141L17.3008 8.56641C17.5156 8.41602 17.7734 8.41602 18.0098 8.52344Z" fill="#255A90"/>
          </svg>
          <p className="name">{camera.name || 'Camera'}</p>
        </div>
        {largeScreen && (
          <div className="expand-panel">
            <button
              className="expand-btn"
              type="button"
              aria-label={expandPanelAriaLabel}
              aria-pressed={isExpanded}
              onClick={toggleExpanded}>
              <FontAwesomeIcon icon={isExpanded ? faArrowLeftToLine : faArrowRightToLine} />
              <span>{isExpanded ? 'Minimize' : 'Expand'}</span>
            </button>
          </div>
        )}
        <ShareURLButton/>
      </div>

      {camera && (
        <div className="popup__content">
          {fromCameraList && isCameraDetailsPath && (
            <Link className="back-link" to={fromCameraList}>
              <FontAwesomeIcon icon={faArrowLeft} />
              {fromCameraList === '/my-cameras' ? 'Back to my cameras' : 'Back to camera list'}
            </Link>
          )}
          <div className="popup__content__title">
            <p className="name">{camera.name}</p>
          </div>
          {nextUpdate && (
            <p className="next-update" data-nosnippet="">Next update attempt {nextUpdate}</p>
          )}

          {authContext.loginStateKnown &&
              <button
                className={`favourite-btn btn-tertiary ${(favCams && favCams.includes(camera.id)) ? 'favourited' : ''}`}
                aria-label={`${(favCams && favCams.includes(camera.id)) ? 'Remove favourite' : 'Add favourite'}`}
                onClick={favoriteHandler}>

                {(favCams && favCams.includes(camera.id)) ?
                  (<React.Fragment><FontAwesomeIcon icon={faStar} /><span>Remove</span></React.Fragment>) :
                  (<React.Fragment><FontAwesomeIcon icon={faStarOutline} /><span>Save</span></React.Fragment>)
                }
              </button>
            }

          <div className="camera-imagery">
            <div className={`camera-imagery__details d-flex ${shouldRenderReplay() ? 'has-replay' : ''}`}>
              <div className="camera-imagery__details__left flex-grow-1">
                <div className={`image-wrap ${updated} ${stale} ${delayed} ${unavailable} ${loading} ${replay ? 'replay' : ''}`}>
                  {shouldRenderReplay() && (
                    <div className={`replay-div ${replay ? 'replay-on' : 'replay-off'}`}>
                      <Form className="replay-the-day">
                        <Form.Check
                          onChange={toggleReplay}
                          type="switch"
                          id="replay-toggle-panel"
                          label="Replay the day"
                          checked={replay} />
                      </Form>
                    </div>
                  )}

                  {!replay && !isLoading && !show && !unavailable && !stale && !delayed && updated && (
                    <div className="card-banner">
                      <FontAwesomeIcon icon={faArrowsRotate} />
                      <p>Image automatically updated to show the latest image received.</p>
                      <button type="button" className="banner-close" aria-label="Close" onClick={handleChildClick}>
                        <FontAwesomeIcon icon={faXmark} />
                      </button>
                    </div>
                  )}

                  {!replay && !isLoading && !show && !unavailable && stale && !delayed && (
                    <div className="card-banner">
                      <div>
                        <FontAwesomeIcon className="icon" icon={faHourglassClock} />

                        <p className="bold">Unable to retrieve latest image.</p>
                        <p className="normal-text">Displaying the last image received. An attempt to retrieve the latest image will be made at the next refresh.</p>

                        <button type="button" className="banner-close" aria-label="Close" onClick={handleChildClick}>
                          <FontAwesomeIcon icon={faXmark} />
                        </button>
                      </div>
                    </div>
                  )}

                  {!replay && !isLoading && !show && !unavailable && stale && delayed && (
                    <div className="card-banner">
                      <div>
                        <FontAwesomeIcon className="icon" icon={faWarning} />

                        <p className="bold">Significant delays in receiving new images</p>
                        <p>This is sometimes due to:</p>
                        <ul>
                          <li>Intermittent data signals in the areas</li>
                          <li>Disruptions from weather</li>
                          <li>Camera malfunction</li>
                        </ul>
                        <p>The image will be updated automatically as soon as the camera comes back online.</p>
                      </div>

                      <button type="button" className="banner-close" aria-label="Close" onClick={handleChildClick}>
                        <FontAwesomeIcon icon={faXmark} />
                      </button>
                    </div>
                  )}

                  <div
                    className="card-img-box"
                    style={{ display: bannerVisible ? 'none' : undefined }}
                    onClick={largeScreen && !replay ? toggleExpanded : undefined}
                    onKeyDown={largeScreen && !replay ? (e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        toggleExpanded();
                      }
                    } : undefined}
                    role={largeScreen && !replay ? 'button' : undefined}
                    tabIndex={largeScreen && !replay ? 0 : undefined}
                    aria-label={imageExpandAriaLabel}>
                    {!replay ? (
                      <>
                        <img
                          ref={imageRef}
                          src={camera.links.imageDisplay}
                          alt={camera.name}
                          onLoad={() => setIsLoading(false)}
                          onError={() => setIsLoading(false)}
                          style={{ display: isLoading || unavailable ? 'none' : 'block' }}
                        />

                        {isLoading ? <Skeleton height={400} /> : null}

                        {!unavailable && !stale && !delayed && updated && !isLoading && show && (
                          <button
                            type="button"
                            className="card-pill"
                            onClick={handleChildClick}>
                            <p>Updated</p>
                            <FontAwesomeIcon icon={faCircleInfo} />
                          </button>
                        )}

                        {!unavailable && stale && !delayed && !isLoading && show && (
                          <button
                            type="button"
                            className="card-pill"
                            onClick={handleChildClick}>
                            <p>Stale</p>
                            <FontAwesomeIcon icon={faCircleInfo} />
                          </button>
                        )}

                        {!unavailable && stale && delayed && !isLoading && show && (
                          <button
                            type="button"
                            className="card-pill"
                            onClick={handleChildClick}>
                            <p>Delayed</p>
                            <FontAwesomeIcon icon={faCircleInfo} />
                          </button>
                        )}

                        {unavailable && !isLoading && (
                          <div className="unavailable-message">
                            <FontAwesomeIcon className="icon" icon={faVideoSlash} />
                            <h3>Image unavailable due to technical difficulties</h3>
                            <p>This is sometimes due to:</p>
                            <ul>
                              <li>Power disruptions to the camera</li>
                              <li>Signal transmission issues</li>
                            </ul>
                            <p>Our technicians have been alerted and service will resume as soon as possible. Repairs are subject to the availability of repair parts and staff’s ability to access the location. Camera functions will return once repairs are complete.</p>
                          </div>
                        )}
                      </>
                    ) : (
                      <ImageGallery
                        ref={refImg}
                        slideInterval={300}
                        items={replayImages}
                        slideDuration={0}
                        showFullscreenButton={false}
                        alt="replay"
                        disableKeyDown={true}
                        renderCustomControls={customControls}
                        renderLeftNav={customLeftNav}
                        renderPlayPauseButton={customPlayPause}
                        renderRightNav={customRightNav}
                        onSlide={index => handleImageSlide(index)}
                        onPlay={play}
                        infinite={false}
                      />
                    )}
                  </div>
                </div>
                <p
                  className={'credit' + (replay ? ' under-replay' : '')}
                  dangerouslySetInnerHTML={{ __html: camera.credit }}>
                </p>
              </div>
              <div className="camera-imagery__details__right">
                {camera.camGroup &&
                  <CameraOrientations
                    camData={camera}
                    loadCamDetails={loadCamDetails}
                    slidesPerView={(!inDrawer && !isExpanded) ? 2 : undefined}
                  />
                }
              </div>
            </div>

            <div className="camera-details__description">
              <p className="bold">Camera details</p>
              <p className="camera-details-info">{parse(camera.caption)}</p>

              <div className="data-card">
                <div className="data-card__row">
                  <div className="data-icon">
                    <FontAwesomeIcon icon={faMountain} />
                  </div>
                  <p className="label">Elevation</p>
                  <p className="data">{camera.elevation}m</p>
                </div>

                {camera.highway != '0' && (
                  <div className="data-card__row">
                    <div className="data-icon">
                      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
                        <g clipPath="url(#clip0_cam_panel_hwy)">
                          <path fillRule="evenodd" clipRule="evenodd" d="M6.24 1.78V1.14H9.97V1.78C9.97 2.25 10.36 2.64 10.83 2.64H14.3L13.78 3.64C13.72 3.76 13.69 3.9 13.69 4.03V11.45C13.72 11.96 13.51 12.8 12.7 13.52C11.9 14.23 10.46 14.86 7.99 14.86C5.52 14.86 4.09 14.23 3.28 13.52C2.47 12.8 2.26 11.97 2.29 11.45V4.03C2.29 3.89 2.26 3.76 2.2 3.64L1.69 2.64H5.38C5.85 2.64 6.24 2.25 6.24 1.78ZM5.77 0C5.5 0 5.28 0.22 5.28 0.49V1.56H0L0.34 2.21L1.21 3.89V11.55C1.17 12.35 1.5 13.47 2.53 14.39C3.58 15.32 5.3 16 8 16C10.7 16 12.43 15.32 13.47 14.39C14.51 13.47 14.83 12.35 14.79 11.55V3.88L15.66 2.2L16 1.55H10.94V0.49C10.94 0.22 10.72 0 10.45 0H5.77ZM5.66 5.63C6 5.63 6.29 5.65 6.55 5.7C6.81 5.74 7.02 5.82 7.2 5.92C7.37 6.02 7.5 6.15 7.59 6.32C7.68 6.48 7.72 6.68 7.72 6.93C7.72 7.22 7.65 7.46 7.52 7.66C7.39 7.86 7.19 7.98 6.93 8.02V8.06C7.06 8.09 7.18 8.13 7.29 8.18C7.4 8.23 7.5 8.3 7.58 8.39C7.66 8.48 7.73 8.59 7.78 8.74C7.83 8.88 7.85 9.05 7.85 9.25C7.85 9.48 7.81 9.68 7.72 9.86C7.63 10.04 7.51 10.2 7.34 10.33C7.18 10.46 6.98 10.56 6.75 10.62C6.52 10.69 6.26 10.72 5.97 10.72H4.06V5.65H5.65L5.66 5.63ZM5.78 7.63C6.09 7.63 6.31 7.58 6.43 7.49C6.55 7.4 6.61 7.25 6.61 7.05C6.61 6.85 6.54 6.71 6.4 6.63C6.26 6.55 6.03 6.51 5.72 6.51H5.15V7.64H5.78V7.63ZM5.15 8.49V9.81H5.86C6.19 9.81 6.41 9.75 6.54 9.62C6.67 9.5 6.73 9.33 6.73 9.12C6.73 8.93 6.66 8.78 6.53 8.66C6.4 8.54 6.16 8.49 5.82 8.49H5.15ZM11.04 6.45C10.62 6.45 10.31 6.61 10.09 6.91C9.87 7.22 9.76 7.64 9.76 8.18C9.76 8.72 9.86 9.14 10.06 9.43C10.26 9.73 10.59 9.87 11.03 9.87C11.24 9.87 11.44 9.85 11.65 9.8C11.86 9.75 12.09 9.68 12.33 9.6V10.5C12.11 10.59 11.88 10.66 11.66 10.7C11.44 10.74 11.2 10.76 10.92 10.76C10.39 10.76 9.96 10.65 9.62 10.44C9.28 10.22 9.03 9.92 8.87 9.53C8.71 9.14 8.63 8.68 8.63 8.16C8.63 7.64 8.72 7.2 8.91 6.8C9.1 6.4 9.37 6.1 9.72 5.88C10.07 5.66 10.51 5.55 11.03 5.55C11.28 5.55 11.54 5.58 11.79 5.65C12.04 5.71 12.29 5.8 12.52 5.91L12.17 6.79C11.98 6.7 11.79 6.62 11.59 6.55C11.4 6.48 11.21 6.45 11.02 6.45H11.04Z" fill="#605E5C"/>
                        </g>
                        <defs>
                          <clipPath id="clip0_cam_panel_hwy">
                            <rect width="16" height="16" fill="white"/>
                          </clipPath>
                        </defs>
                      </svg>
                    </div>
                    <p className="label">Highway</p>
                    <p className="data">{camera.highway === '1' ? 'Trans Canada' : camera.highway}</p>
                  </div>
                )}
              </div>
            </div>

            <NearbyWeathers camera={camera} />
          </div>

          <PollingComponent runnable={updateCamera} interval={5000} />

        </div>
      )}
    </div>
  );
}
