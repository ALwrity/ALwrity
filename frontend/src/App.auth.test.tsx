import React, { act } from 'react';
import { afterEach, beforeEach, expect, jest, test } from '@jest/globals';
import { createRoot, Root } from 'react-dom/client';
import App from './App';

let mockAuth: { isLoaded: boolean; isSignedIn?: boolean };
let mockClerkSession: object | null;
let mockOnboardingComplete: boolean;
let mockSubscription: { active: boolean; plan: string };
const mockOpenSignIn = jest.fn();
const mockCheckSubscription = jest.fn();
const mockInitializeOnboarding = jest.fn();

jest.mock('@clerk/clerk-react', () => ({
  ClerkProvider: ({ children }: { children: React.ReactNode }) => children,
  useAuth: () => mockAuth,
  useClerk: () => ({
    get session() { return mockClerkSession; },
    openSignIn: mockOpenSignIn,
  }),
  useUser: () => ({ user: null }),
}));
jest.mock('./components/App/CopilotWrappers', () => ({
  AuthenticatedCopilotWrapper: ({ children }: { children: React.ReactNode }) => children,
  ConditionalCopilotKit: ({ children }: { children: React.ReactNode }) => children,
}));
jest.mock('./components/App/TokenInstaller', () => () => null);
jest.mock('./hooks/useOAuthTokenAlerts', () => ({ useOAuthTokenAlerts: () => undefined }));
jest.mock('./contexts/OnboardingContext', () => ({
  OnboardingProvider: ({ children }: { children: React.ReactNode }) => children,
  useOnboarding: () => ({
    loading: false,
    error: null,
    data: {},
    isOnboardingComplete: mockOnboardingComplete,
    initializeOnboarding: mockInitializeOnboarding,
  }),
}));
jest.mock('./contexts/SubscriptionContext', () => ({
  SubscriptionProvider: ({ children }: { children: React.ReactNode }) => children,
  useSubscription: () => ({
    loading: false,
    subscription: mockSubscription,
    checkSubscription: mockCheckSubscription,
  }),
}));
jest.mock('./utils/demoMode', () => ({
  shouldSkipOnboarding: () => false,
  isFeatureOnlyAllowedPath: () => false,
}));
jest.mock('./components/shared/FeatureRoute', () => () => null);
jest.mock('./components/Pricing/PricingPage', () => () => <h1>Pricing fixture</h1>);
jest.mock('./components/OnboardingWizard/Wizard', () => () => <h1>Onboarding fixture</h1>);
jest.mock('./components/MainDashboard/MainDashboard', () => () => <h1>Dashboard fixture</h1>);
jest.mock('./components/Landing/Landing', () => {
  const NavAuthButton = require('./components/Landing/NavAuthButton').default;
  const EnterpriseCTA = require('./components/Landing/EnterpriseCTA').default;
  return () => (
    <>
      <h1>Marketing fixture</h1>
      <NavAuthButton />
      <EnterpriseCTA />
    </>
  );
});

let container: HTMLDivElement;
let root: Root;
const originalClerkKey = process.env.REACT_APP_CLERK_PUBLISHABLE_KEY;
const originalSkipSignIn = process.env.REACT_APP_SKIP_SIGNIN;
const originalObserver = globalThis.IntersectionObserver;

class TestIntersectionObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  mockAuth = { isLoaded: true, isSignedIn: false };
  mockClerkSession = null;
  mockSubscription = { active: true, plan: 'pro' };
  mockOnboardingComplete = true;
  process.env.REACT_APP_CLERK_PUBLISHABLE_KEY = 'test-key';
  delete process.env.REACT_APP_SKIP_SIGNIN;
  window.history.replaceState(null, '', '/');
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  Object.assign(globalThis, {
    IS_REACT_ACT_ENVIRONMENT: true,
    IntersectionObserver: TestIntersectionObserver,
  });
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  jest.useRealTimers();
  Object.assign(globalThis, {
    IS_REACT_ACT_ENVIRONMENT: undefined,
    IntersectionObserver: originalObserver,
  });
  if (originalClerkKey === undefined) delete process.env.REACT_APP_CLERK_PUBLISHABLE_KEY;
  else process.env.REACT_APP_CLERK_PUBLISHABLE_KEY = originalClerkKey;
  if (originalSkipSignIn === undefined) delete process.env.REACT_APP_SKIP_SIGNIN;
  else process.env.REACT_APP_SKIP_SIGNIN = originalSkipSignIn;
});

async function renderApp() {
  await act(async () => root.render(<App />));
}

async function finishSubscriptionCheck() {
  await act(async () => {
    jest.advanceTimersByTime(100);
  });
}

function clickMarketingCTA(label = 'Start creating now') {
  const button = Array.from(container.querySelectorAll('button')).find(
    (candidate) => candidate.textContent?.includes(label),
  );
  expect(button).toBeDefined();
  act(() => button?.click());
}

test('root waits for Clerk and then shows the signed-out landing page', async () => {
  mockAuth = { isLoaded: false };
  await renderApp();
  expect(container.textContent).toContain('Checking your session...');
  expect(container.querySelector('button')).toBeNull();
  expect(mockCheckSubscription).not.toHaveBeenCalled();

  mockAuth = { isLoaded: true, isSignedIn: false };
  await renderApp();
  expect(container.textContent).toContain('Marketing fixture');
  expect(window.location.pathname).toBe('/');
  clickMarketingCTA();
  expect(mockOpenSignIn).toHaveBeenCalledWith({
    forceRedirectUrl: '/',
    signUpForceRedirectUrl: '/',
  });
});

test.each([
  ['pricing for a new account', { active: false, plan: 'none' }, false, '/pricing', 'Pricing fixture'],
  ['onboarding for an incomplete account', { active: true, plan: 'pro' }, false, '/onboarding', 'Onboarding fixture'],
  ['dashboard for an onboarded account', { active: true, plan: 'pro' }, true, '/dashboard', 'Dashboard fixture'],
] as const)('signing in at the root opens %s once', async (_, subscription, completed, path, heading) => {
  mockSubscription = subscription;
  mockOnboardingComplete = completed;
  await renderApp();
  expect(container.textContent).toContain('Marketing fixture');

  mockAuth = { isLoaded: true, isSignedIn: true };
  await renderApp();
  expect(container.textContent).not.toContain('Marketing fixture');
  const historyLength = window.history.length;
  await finishSubscriptionCheck();
  await finishSubscriptionCheck();

  expect(window.location.pathname).toBe(path);
  expect(container.textContent).toContain(heading);
  expect(window.history.length).toBe(historyLength);
  expect(mockCheckSubscription).toHaveBeenCalledTimes(1);
  expect(mockOpenSignIn).not.toHaveBeenCalled();
});

test('a returning user who opens the root gets the dashboard without a landing screen', async () => {
  mockAuth = { isLoaded: true, isSignedIn: true };
  await renderApp();
  expect(container.textContent).not.toContain('Marketing fixture');
  await finishSubscriptionCheck();
  expect(window.location.pathname).toBe('/dashboard');
  expect(container.textContent).toContain('Dashboard fixture');
});

test('a signed-out visit to a protected page settles on the signed-out landing route', async () => {
  window.history.replaceState(null, '', '/dashboard');
  await renderApp();
  expect(window.location.pathname).toBe('/');
  expect(container.textContent).toContain('Marketing fixture');
  expect(mockCheckSubscription).not.toHaveBeenCalled();
});

test('a public marketing CTA does not open Clerk while it is loading', async () => {
  window.history.replaceState(null, '', '/home');
  mockAuth = { isLoaded: false };
  await renderApp();
  clickMarketingCTA();
  expect(window.location.pathname).toBe('/home');
  expect(mockOpenSignIn).not.toHaveBeenCalled();
});

test('the public marketing CTA takes an existing session through the normal subscription check', async () => {
  window.history.replaceState(null, '', '/home');
  mockAuth = { isLoaded: true, isSignedIn: true };
  mockSubscription = { active: false, plan: 'none' };
  await renderApp();
  expect(container.textContent).toContain('Marketing fixture');
  clickMarketingCTA();
  await finishSubscriptionCheck();
  expect(window.location.pathname).toBe('/pricing');
  expect(mockCheckSubscription).toHaveBeenCalledTimes(1);
  expect(mockOpenSignIn).not.toHaveBeenCalled();
});

test('a newly established Clerk session prevents a modal even before auth rerenders', async () => {
  window.history.replaceState(null, '', '/home');
  await renderApp();
  mockClerkSession = {};
  // Clerk's session changed before its authentication hook rerendered.
  clickMarketingCTA();
  expect(window.location.pathname).toBe('/');
  expect(mockOpenSignIn).not.toHaveBeenCalled();
});

test('the welcome button returns signed-out users to the root after authentication', async () => {
  window.history.replaceState(null, '', '/home');
  await renderApp();
  clickMarketingCTA('Welcome');
  expect(mockOpenSignIn).toHaveBeenCalledWith({
    forceRedirectUrl: '/',
    signUpForceRedirectUrl: '/',
  });
});
