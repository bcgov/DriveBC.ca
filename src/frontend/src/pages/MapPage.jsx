// React
import React, { useEffect, useState, useRef } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';

// Redux
import { useDispatch, useSelector } from "react-redux";
import {
  clearSearchedRoutes,
  clearSelectedRoute,
  updateRouteDistance,
  updateSearchLocationFrom,
  updateSearchLocationTo,
  updateShowRouteObjs
} from "../slices";


// Internal imports
// import { HeaderHeightContext } from '../App';

// External Imports
import { DndProvider } from 'react-dnd-multi-backend';
import { HTML5toTouch } from 'rdndmb-html5-to-touch';
import { useMediaQuery } from '@uidotdev/usehooks';

import { shortenToOneDecimal } from "../Components/data/routes";
import MapWrapper from '../Components/map/MapWrapper';
import {
  getMapFeatureRoute,
  isMapFeatureNoindex,
  isMapFeatureSelected,
  resetSeoMetadata,
  setSeoNoindex,
} from '../Components/shared/seo';

// Styling
import '../Components/map/Map.scss';

export default function MapPage() {
  /* Setup */
  // Redux
  const dispatch = useDispatch();

  // Navigation
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const favRoutes = useSelector(state => state.user.favRoutes);
  const featureRoute = getMapFeatureRoute(location.pathname);
  const featureSelected = isMapFeatureSelected(location.pathname, searchParams);
  // Snapshot before map navigations replace location.state (path string or false)
  const fromCameraList = useRef(location.state?.fromCameraList || false).current;

  const getReferenceParams = () => {
    if (featureRoute) {
      return {
        type: featureRoute.type,
        id: featureRoute.id,
        display_category: null,
        coastal: featureRoute.path === 'coastal-ferry',
      };
    }

    return {
      type: searchParams.get('type'),
      id: searchParams.get('id'),
      display_category: searchParams.get('display_category'),
      coastal: searchParams.has('coastal') ? searchParams.get('coastal') === 'true' : undefined,
    };
  }
  const [referenceData, setReferenceData] = useState(null);

  // Effects
  useEffect(() => {
    if (!featureSelected) {
      resetSeoMetadata();
    }
  }, [featureSelected]);

  const featureNoindex = isMapFeatureNoindex(location.pathname, searchParams);
  useEffect(() => {
    setSeoNoindex(featureNoindex);
    return () => setSeoNoindex(false);
  }, [featureNoindex]);

  useEffect(() => {
    setReferenceData(getReferenceParams());
  }, [searchParams, location.pathname]);

  useEffect(() => {
    populateRoutesFromNotification();
  }, []);

  // Route notification links carry only the saved route's ID; load the route
  // once the signed-in user's saved routes are available
  const notificationRouteLoadedRef = useRef(false);
  useEffect(() => {
    const routeId = searchParams.get('route');
    if (!routeId || !favRoutes || notificationRouteLoadedRef.current) {
      return;
    }

    // favRoutes may first come from browser storage; wait for the fresh list
    // from the API if the route isn't in it
    const savedRoute = favRoutes.find(route => String(route.id) === routeId);
    if (!savedRoute) {
      return;
    }

    notificationRouteLoadedRef.current = true;
    showNotificationRoute(
      { geometry: savedRoute.start_point, label: savedRoute.start },
      { geometry: savedRoute.end_point, label: savedRoute.end },
      savedRoute.distance,
    );
  }, [favRoutes]);

  /* Helpers */
  const showNotificationRoute = (start, end, distance) => {
    dispatch(clearSearchedRoutes());
    dispatch(clearSelectedRoute());
    dispatch(updateRouteDistance(shortenToOneDecimal(parseFloat(distance))));
    dispatch(updateShowRouteObjs(true));
    dispatch(updateSearchLocationFrom([start]));
    dispatch(updateSearchLocationTo([end]));
  }

  const parsePoint = (value) => ({
    type: 'Point',
    coordinates: value.split(',').map(parseFloat),
  });

  // DBC22-3396: links in alert emails sent before routes were linked by ID
  // carry the route's addresses and coordinates
  const populateRoutesFromNotification = () => {
    const routeDistance = searchParams.get('route_distance');
    if (!routeDistance) {
      return;
    }

    showNotificationRoute(
      { geometry: parsePoint(searchParams.get('route_start_point')), label: searchParams.get('route_start') },
      { geometry: parsePoint(searchParams.get('route_end_point')), label: searchParams.get('route_end') },
      routeDistance,
    );
  }

  // const { headerHeightContext } = useContext(HeaderHeightContext);

  const smallScreen = useMediaQuery('only screen and (max-width: 575px)');

  /* Rendering */
  // Main component
  return (
    <DndProvider options={HTML5toTouch}>
      <div className="map-page map-wrap">
        {referenceData &&
          <MapWrapper referenceData={referenceData} fromCameraList={fromCameraList} />
        }
      </div>
    </DndProvider>
  );
}
