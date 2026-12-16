export const EMAIL_UNVERIFIED = 'email_unverified';

/** An API error that keeps the response's status and machine-readable code. */
export class ApiError extends Error {
  status: number;

  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

/**
 * The machine-readable code of an error body. The Go api answers with
 * {error: {message, code}}; adopt with {detail, code}.
 */
export const errorCodeOf = (body: any): string | undefined => {
  if (!body || typeof body !== 'object') return undefined;
  if (typeof body.code === 'string') return body.code;
  if (body.error && typeof body.error.code === 'string') return body.error.code;
  return undefined;
};

export const isEmailUnverified = (err: unknown): boolean =>
  err instanceof ApiError &&
  err.status === 403 &&
  err.code === EMAIL_UNVERIFIED;

/** Strictly the boolean true: a missing claim is not a verified email. */
export const hasVerifiedEmail = (user?: {
  email_verified?: unknown;
}): boolean => user?.email_verified === true;

/**
 * What a signed-in visitor sees: the verify-email page when the ID token or
 * the API says the email is not verified, otherwise the app.
 */
export const sessionGate = ({
  isAuthenticated,
  emailVerified,
  createUserError,
}: {
  isAuthenticated: boolean;
  emailVerified: boolean;
  createUserError: unknown;
}): 'app' | 'verify-email' => {
  if (!isAuthenticated) return 'app';
  if (!emailVerified || isEmailUnverified(createUserError))
    return 'verify-email';
  return 'app';
};
