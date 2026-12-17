import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import {
  fetchCurrentUser,
  loginRequest,
  registerCustomerRequest,
} from '../api/auth';
import {
  clearStoredToken,
  extractApiError,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
} from '../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => getStoredToken());
  const [user, setUser] = useState(null);
  const [isLoading, setIsLoading] = useState(() => Boolean(getStoredToken()));
  const [sessionNotice, setSessionNotice] = useState(null);

  const clearSessionNotice = useCallback(() => {
    setSessionNotice(null);
  }, []);

  const logout = useCallback((notice = null) => {
    clearStoredToken();
    setToken(null);
    setUser(null);
    setIsLoading(false);
    setSessionNotice(notice);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(({ hadToken, apiError }) => {
      setToken(null);
      setUser(null);
      setIsLoading(false);
      if (hadToken) {
        setSessionNotice(
          apiError?.message || 'Your session has expired. Please sign in again.',
        );
      }
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  const hydrateUser = useCallback(async () => {
    const activeToken = getStoredToken();
    if (!activeToken) {
      setToken(null);
      setUser(null);
      setIsLoading(false);
      return null;
    }

    setIsLoading(true);
    try {
      const profile = await fetchCurrentUser();
      setToken(activeToken);
      setUser(profile);
      return profile;
    } catch (error) {
      const parsed = extractApiError(error, 'Session is no longer valid.');
      clearStoredToken();
      setToken(null);
      setUser(null);
      setSessionNotice(parsed.message);
      return null;
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    hydrateUser();
  }, [hydrateUser]);

  const applyAuthTokenResponse = useCallback((authPayload) => {
    setStoredToken(authPayload.access_token);
    setToken(authPayload.access_token);
    setUser(authPayload.user);
    setSessionNotice(null);
    setIsLoading(false);
    return authPayload.user;
  }, []);

  const login = useCallback(
    async (credentials) => {
      const authPayload = await loginRequest(credentials);
      return applyAuthTokenResponse(authPayload);
    },
    [applyAuthTokenResponse],
  );

  const registerCustomer = useCallback(
    async (payload) => {
      const authPayload = await registerCustomerRequest(payload);
      return applyAuthTokenResponse(authPayload);
    },
    [applyAuthTokenResponse],
  );

  const value = useMemo(
    () => ({
      user,
      token,
      isAuthenticated: Boolean(token && user),
      isLoading,
      sessionNotice,
      clearSessionNotice,
      login,
      registerCustomer,
      logout,
      refreshUser: hydrateUser,
    }),
    [
      user,
      token,
      isLoading,
      sessionNotice,
      clearSessionNotice,
      login,
      registerCustomer,
      logout,
      hydrateUser,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside an AuthProvider.');
  }
  return ctx;
}
