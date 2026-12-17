import { configureStore } from '@reduxjs/toolkit';
import { describe, expect, it } from 'vitest';

import routesReducer, { updateSearchedRoutes, updateSelectedRoute } from '../../slices/routesSlice';
import userReducer, { updateEmailSubscriptions, updateFavCams, updateFavRoutes, updatePendingAction } from '../../slices/userSlice';
import { logoutDispatch } from './account';

const savedRoute = { id: 7, saved: true, label: 'Home to work', start: 'Home', end: 'Work', distance: 12.3 };
const unsavedRoute = { id: null, saved: false, label: null, start: 'A', end: 'B', distance: 45.6 };

const signedInStore = () => {
  const store = configureStore({ reducer: { user: userReducer, routes: routesReducer } });
  store.dispatch(updateFavRoutes([savedRoute]));
  store.dispatch(updateFavCams([1, 2]));
  store.dispatch(updateEmailSubscriptions([{ id: 3 }]));
  store.dispatch(updatePendingAction({ action: 'pushFavRoute' }));
  store.dispatch(updateSelectedRoute(savedRoute));
  store.dispatch(updateSearchedRoutes([savedRoute, unsavedRoute]));
  return store;
};

describe('logoutDispatch', () => {
  it("clears the previous user's data and unlinks saved routes", () => {
    const store = signedInStore();
    const { selectedRoute, searchedRoutes } = store.getState().routes;

    logoutDispatch(store.dispatch, selectedRoute, searchedRoutes);

    const { user, routes } = store.getState();
    expect(user.favRoutes).toBeNull();
    expect(user.favCams).toBeNull();
    expect(user.emailSubscriptions).toBeNull();
    expect(routes.selectedRoute).toMatchObject({ id: null, saved: false, label: null, start: 'Home' });
    expect(JSON.stringify(routes)).not.toContain('Home to work');
  });

  it('keeps a sign-in action that is waiting to run', () => {
    const store = signedInStore();
    logoutDispatch(store.dispatch, null, []);
    expect(store.getState().user.pendingAction).toEqual({ action: 'pushFavRoute' });
  });
});
