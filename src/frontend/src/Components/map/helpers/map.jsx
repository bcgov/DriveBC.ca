// Internal imports
import { redLocationMarkup, setLocationPin } from './';

// Map & geospatial imports
import { fromLonLat, transformExtent } from 'ol/proj';
import bbox from '@turf/bbox';
import { lineString } from '@turf/helpers';

// Map transformation
export const transformFeature = (feature, sourceCRS, targetCRS) => {
  const clone = feature.clone();
  clone.getGeometry().transform(sourceCRS, targetCRS);
  return clone;
};

// Zoom and pan
// Mobile drawer default snap is 50% (Map.jsx snapPointRef)
const MOBILE_DRAWER_FRACTION = 0.5;
export const DESKTOP_PANEL_WIDTH = 390; // Map.scss .side-panel
export const EXPANDED_CAMERA_PANEL_WIDTH = 1046; // Map.scss .side-panel.open.expanded
// Matches .side-panel.open.expanded margin-left + margin-right (1rem each)
const EXPANDED_PANEL_MARGIN = 32;
// Below this, expanded panel fills the map — no useful space to recenter into
export const EXPANDED_CAMERA_RECENTER_MIN_WIDTH =
  EXPANDED_CAMERA_PANEL_WIDTH + EXPANDED_PANEL_MARGIN; // 1078
const FIT_MARGIN = 56; // keep endpoints off map edge

// Matches Map.scss: min(1046px, calc(100% - 2rem))
export const getExpandedCameraPanelWidth = (mapWidth) => {
  if (!mapWidth) {
    return EXPANDED_CAMERA_PANEL_WIDTH;
  }

  return Math.min(EXPANDED_CAMERA_PANEL_WIDTH, mapWidth - EXPANDED_PANEL_MARGIN);
};

// Center of the map area beside a left-side panel (panel overlays the map)
export const getPanelAnchorXFraction = (mapWidth, panelWidth) => {
  if (!mapWidth) {
    return 0.5;
  }

  return (((mapWidth - panelWidth) / 2) + panelWidth) / mapWidth;
};

export const fitMap = (routes, mapView, mapRef) => {
  // Only apply to map page when at least one route is returned
  if (!Array.isArray(routes) || routes.length === 0) {
    return;
  }

  // Not called in map, set pendingFit to true and return
  if (!mapView || !mapView.current) {
    localStorage.setItem("pendingFit", 'true');
    return;
  }

  // Initialize the combined bounding box with the first route's bounding box
  const combinedBbox = bbox(lineString(routes[0].route));

  // Iterate over the remaining routes and extend the combined bounding box
  for (let i = 1; i < routes.length; i++) {
    const routeBbox = bbox(lineString(routes[i].route));
    combinedBbox[0] = Math.min(combinedBbox[0], routeBbox[0]);
    combinedBbox[1] = Math.min(combinedBbox[1], routeBbox[1]);
    combinedBbox[2] = Math.max(combinedBbox[2], routeBbox[2]);
    combinedBbox[3] = Math.max(combinedBbox[3], routeBbox[3]);
  }

  // Transform the combined bounding box to the map's projection
  const routeExtent = transformExtent(combinedBbox, 'EPSG:4326', 'EPSG:3857');

  // Assume panels open: mobile bottom drawer, desktop L/R side panels
  const mapSize = mapRef?.current?.getSize?.();
  const isMobile = window.matchMedia('only screen and (max-width: 767px)').matches;
  const side = DESKTOP_PANEL_WIDTH + FIT_MARGIN;
  const padding = isMobile && mapSize?.[1]
    ? [
        FIT_MARGIN,
        FIT_MARGIN,
        Math.round(mapSize[1] * MOBILE_DRAWER_FRACTION) + FIT_MARGIN,
        FIT_MARGIN,
      ]
    : [FIT_MARGIN, side, FIT_MARGIN, side];

  mapView.current.fit(routeExtent, { duration: 1000, padding });
  localStorage.setItem("pendingFit", 'false');
}

export const setZoomPan = (mapView, zoom, panCoords) => {
  if (!mapView.current) {
    return;
  }

  const args = {
    duration: 1000
  };

  if (zoom) {
    args.zoom = zoom;
  }

  if (panCoords) {
    args.center = panCoords;
  }

  mapView.current.animate(args);
};

// Used when we want to center on somewhere that's not the actual center
export const setZoomPanAnchored = (
  mapRef,
  mapView,
  zoom,
  coordinate,
  anchorXFraction,
  anchorYFraction
) => {
  if (!mapView.current || !mapRef.current) {
    return;
  }

  const size = mapRef.current.getSize();
  if (!size) {
    setZoomPan(mapView, zoom, coordinate);
    return;
  }

  const view = mapView.current;
  const position = [size[0] * anchorXFraction, size[1] * anchorYFraction];
  const prevCenter = view.getCenter().slice();
  view.centerOn(coordinate, size, position);
  const targetCenter = view.getCenter().slice();
  view.setCenter(prevCenter);

  const args = { duration: 1000, center: targetCenter };
  if (zoom) {
    args.zoom = zoom;
  }
  view.animate(args);
};

export const zoomIn = (mapView) => {
  if (!mapView.current) {
    return;
  }

  setZoomPan(mapView, mapView.current.getZoom() + 1);
}

export const zoomOut = (mapView) => {
  if (!mapView.current) {
    return;
  }

  setZoomPan(mapView, mapView.current.getZoom() - 1);
}

export const toggleMyLocation = (mapRef, mapView, setMyLocationLoading, setMyLocation, setShowLocationAccessError) => {
  if ('geolocation' in navigator) {
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const { latitude, longitude } = position.coords;
        if (
          position.coords.longitude <= -113.7 &&
          position.coords.longitude >= -139.3 &&
          position.coords.latitude <= 60.1 &&
          position.coords.latitude >= 48.2
        ) {

          // Fake feature for current location
          const myLocation = {
            "type": "Feature",
            "geometry": {
              "type": "Point",
              "crs": {
                "type": "EPSG",
                "properties": {
                  "code": 4326
                }
              },
              "coordinates": [
                position.coords.longitude,
                position.coords.latitude
              ]
            },
            "label": "Current location"
          };

          setMyLocation(myLocation);
          setZoomPan(mapView, 9, fromLonLat([longitude, latitude]));
          setMyLocationLoading(false);

        } else {
          // set my location to the center of BC for users outside of BC
          setZoomPan(mapView, 9, fromLonLat([-126.5, 54.2]));
          setMyLocationLoading(false);
        }
      },
      error => {
        // The user has blocked location access
        if (error.code === error.PERMISSION_DENIED) {
          setShowLocationAccessError(true);
          setMyLocationLoading(false);

        } else {
          // Zoom out and center to BC if location not available
          setZoomPan(mapView, 9, fromLonLat([-126.5, 54.2]));
          setMyLocationLoading(false);
        }
      },
      {
        maximumAge: 30000, // 30 seconds
      }
    );
  }
}

export const calculateCenter = (referenceData) => {
  return Array.isArray(referenceData.location.coordinates[0])
    ? fromLonLat(
        referenceData.location.coordinates[
          Math.floor(referenceData.location.coordinates.length / 2)
        ],
      )
    : fromLonLat(referenceData.location.coordinates);
}

export const removeOverlays = (mapRef) => {
  // map not initialized i.e. in cam list, do nothing
  if (!mapRef || !mapRef.current) {
    return;
  }

  // Clone the overlays array to avoid issues when modifying the array during iteration
  const overlaysArray = [...mapRef.current.getOverlays().getArray()];

  overlaysArray.forEach((overlay) => {
    if (overlay.pinName === undefined) {
      mapRef.current.removeOverlay(overlay);
    }
  });
};
