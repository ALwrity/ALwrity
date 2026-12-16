import { useAuth, useClerk } from '@clerk/clerk-react';
import { useNavigate } from 'react-router-dom';

export default function useLandingSignIn() {
  const { isLoaded, isSignedIn } = useAuth();
  const clerk = useClerk();
  const navigate = useNavigate();

  // The root route applies the usual subscription and onboarding checks.
  return (destination = '/') => {
    if (!isLoaded) return;

    if (isSignedIn || clerk.session) {
      navigate(destination);
      return;
    }

    clerk.openSignIn({
      forceRedirectUrl: destination,
      signUpForceRedirectUrl: destination,
    });
  };
}
