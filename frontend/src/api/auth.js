import { apiClient } from './client';

/**
 * POST /api/v1/auth/login
 * Request: { email, password }
 * Response: { access_token, token_type, expires_in, user }
 */
export async function loginRequest({ email, password }) {
  const response = await apiClient.post('/auth/login', {
    email,
    password,
  });
  return response.data;
}

/**
 * POST /api/v1/auth/register (Customer-only invitation sign-up)
 * Request: { full_name, email, password, invitation_code }
 * Response: { access_token, token_type, expires_in, user }
 */
export async function registerCustomerRequest({
  full_name,
  email,
  password,
  invitation_code,
}) {
  const response = await apiClient.post('/auth/register', {
    full_name,
    email,
    password,
    invitation_code,
  });
  return response.data;
}

/**
 * GET /api/v1/auth/me
 * Response: UserResponse
 */
export async function fetchCurrentUser() {
  const response = await apiClient.get('/auth/me');
  return response.data;
}

/**
 * POST /api/v1/auth/forgot-password
 * Request: { email }
 * Response: { message }
 */
export async function forgotPasswordRequest({ email }) {
  const response = await apiClient.post('/auth/forgot-password', {
    email,
  });
  return response.data;
}

/**
 * POST /api/v1/auth/reset-password/validate
 * Request: { token }
 * Response: { valid, expires_at }
 */
export async function validateResetTokenRequest({ token }) {
  const response = await apiClient.post('/auth/reset-password/validate', {
    token,
  });
  return response.data;
}

/**
 * POST /api/v1/auth/reset-password
 * Request: { token, new_password, confirm_password }
 * Response: { message }
 */
export async function resetPasswordRequest({ token, new_password, confirm_password }) {
  const response = await apiClient.post('/auth/reset-password', {
    token,
    new_password,
    confirm_password,
  });
  return response.data;
}
