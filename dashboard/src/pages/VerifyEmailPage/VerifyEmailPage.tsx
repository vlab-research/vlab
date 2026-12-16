import { useEffect, useState } from 'react';
import { useAuth0 } from '@auth0/auth0-react';
import PrimaryButton from '../../components/PrimaryButton';
import SecondaryButton from '../../components/SecondaryButton';
import { ReactComponent as Logo } from '../../assets/logo.svg';
import { hasVerifiedEmail } from '../../helpers/emailVerification';

// Once per page load, so a session the API keeps refusing cannot loop.
let autoRechecked = false;

const VerifyEmailPage = ({ onVerified }: { onVerified: () => void }) => {
  const {
    user,
    getAccessTokenSilently,
    getIdTokenClaims,
    loginWithRedirect,
    logout,
  } = useAuth0();
  const [checking, setChecking] = useState(false);
  const [stillUnverified, setStillUnverified] = useState(false);

  // The claim is fixed when a token is issued, so seeing a verification that
  // happened since takes new tokens. Without an Auth0 session, sign in again.
  const recheck = async () => {
    setChecking(true);
    try {
      await getAccessTokenSilently({ ignoreCache: true });
    } catch (e) {
      loginWithRedirect();
      return;
    }
    const claims = await getIdTokenClaims();
    setChecking(false);
    if (hasVerifiedEmail(claims)) {
      onVerified();
    } else {
      setStillUnverified(true);
    }
  };

  // The ID token says verified but the API refused: the access token predates
  // the verification.
  useEffect(() => {
    if (!autoRechecked && hasVerifiedEmail(user)) {
      autoRechecked = true;
      recheck();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="h-screen flex bg-gray-100 justify-center pt-12">
      <div className="max-w-lg">
        <div className="flex justify-center pb-8">
          <Logo className="h-12 self-center" title="Virtual Lab logo" />
        </div>

        <div className="bg-white shadow overflow-hidden rounded-none sm:rounded-md px-9 sm:px-12 pt-8 pb-10">
          <p className="text-3xl text-gray-900 text-center">
            Verify your email address
          </p>

          <p className="pt-5 text-lg text-gray-900 text-center">
            We sent a verification link to{' '}
            <strong>{user?.email || 'your email address'}</strong>. Open it,
            then come back and press Continue.
          </p>

          <p className="pt-3 text-base text-gray-600 text-center">
            Didn&apos;t get the email? Ask the Virtual Lab team to resend it.
          </p>

          {stillUnverified && (
            <p
              className="pt-3 text-base text-red-600 text-center"
              data-testid="still-unverified"
            >
              Your email is still not verified. Check your inbox and spam folder
              for the link.
            </p>
          )}

          <div className="flex justify-center gap-4 pt-8">
            <PrimaryButton
              size="400"
              loading={checking}
              onClick={recheck}
              testId="verify-email-continue"
            >
              I&apos;ve verified, continue
            </PrimaryButton>
            <SecondaryButton
              size="400"
              onClick={() => logout({ returnTo: window.location.origin })}
              testId="verify-email-sign-out"
            >
              Sign out
            </SecondaryButton>
          </div>
        </div>
      </div>
    </div>
  );
};

export default VerifyEmailPage;
