import {
  ApiError,
  errorCodeOf,
  hasVerifiedEmail,
  isEmailUnverified,
  sessionGate,
} from './emailVerification';

describe('errorCodeOf', () => {
  it('reads the code from either backend', () => {
    expect(errorCodeOf({ detail: 'm', code: 'email_unverified' })).toBe(
      'email_unverified'
    );
    expect(
      errorCodeOf({ error: { message: 'm', code: 'email_unverified' } })
    ).toBe('email_unverified');
  });

  it('is undefined for a body without one', () => {
    expect(errorCodeOf({ error: 'JWT is invalid' })).toBeUndefined();
    expect(errorCodeOf({ detail: 'Not found' })).toBeUndefined();
    expect(errorCodeOf(null)).toBeUndefined();
  });
});

describe('isEmailUnverified', () => {
  it('matches only the 403 with the email_unverified code', () => {
    expect(isEmailUnverified(new ApiError('m', 403, 'email_unverified'))).toBe(
      true
    );
    expect(isEmailUnverified(new ApiError('m', 403, 'api_key_required'))).toBe(
      false
    );
    expect(isEmailUnverified(new ApiError('m', 401, 'email_unverified'))).toBe(
      false
    );
    expect(isEmailUnverified(new Error('email_unverified'))).toBe(false);
  });
});

describe('hasVerifiedEmail', () => {
  it('accepts only the boolean true', () => {
    expect(hasVerifiedEmail({ email_verified: true })).toBe(true);
    expect(hasVerifiedEmail({ email_verified: false })).toBe(false);
    expect(hasVerifiedEmail({ email_verified: 'true' })).toBe(false);
    expect(hasVerifiedEmail({})).toBe(false);
    expect(hasVerifiedEmail(undefined)).toBe(false);
  });
});

describe('sessionGate', () => {
  const refused = new ApiError('m', 403, 'email_unverified');

  it('shows the app to a verified user', () => {
    expect(
      sessionGate({
        isAuthenticated: true,
        emailVerified: true,
        createUserError: null,
      })
    ).toBe('app');
  });

  it('shows the verify page when the ID token is not verified', () => {
    expect(
      sessionGate({
        isAuthenticated: true,
        emailVerified: false,
        createUserError: null,
      })
    ).toBe('verify-email');
  });

  it('shows the verify page when the API refuses the session', () => {
    expect(
      sessionGate({
        isAuthenticated: true,
        emailVerified: true,
        createUserError: refused,
      })
    ).toBe('verify-email');
  });

  it('leaves other errors and signed-out visitors to the app', () => {
    expect(
      sessionGate({
        isAuthenticated: true,
        emailVerified: true,
        createUserError: new ApiError('m', 500),
      })
    ).toBe('app');
    expect(
      sessionGate({
        isAuthenticated: false,
        emailVerified: false,
        createUserError: null,
      })
    ).toBe('app');
  });
});
