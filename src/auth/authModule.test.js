// All mock fns must be created INSIDE the factory to avoid hoisting issues.
// We access them via require('amazon-cognito-identity-js')._mocks after.
jest.mock('amazon-cognito-identity-js', () => {
  const mSignUp = jest.fn();
  const mGetCurrentUser = jest.fn();
  const mConfirmReg = jest.fn();
  const mAuthUser = jest.fn();
  const mSignOut = jest.fn();
  const mGetSession = jest.fn();
  const mGetUsername = jest.fn().mockReturnValue('test@example.com');

  const MockPool = jest.fn();
  MockPool.prototype.signUp = mSignUp;
  MockPool.prototype.getCurrentUser = mGetCurrentUser;

  const MockUser = jest.fn();
  MockUser.prototype.confirmRegistration = mConfirmReg;
  MockUser.prototype.authenticateUser = mAuthUser;
  MockUser.prototype.signOut = mSignOut;
  MockUser.prototype.getSession = mGetSession;
  MockUser.prototype.getUsername = mGetUsername;

  return {
    __esModule: true,
    CognitoUserPool: MockPool,
    CognitoUser: MockUser,
    AuthenticationDetails: jest.fn(),
    CognitoUserAttribute: jest.fn(),
    _m: { mSignUp, mGetCurrentUser, mConfirmReg, mAuthUser, mSignOut, mGetSession, mGetUsername },
  };
});

const cognito = require('amazon-cognito-identity-js');
const { mSignUp, mGetCurrentUser, mConfirmReg, mAuthUser, mSignOut: mSO, mGetSession, mGetUsername } = cognito._m;
const { configureAuth, signUp, confirmSignUp, signIn, signOut, getCurrentSession, mapAuthError } = require('./auth');

beforeEach(() => {
  mSignUp.mockClear();
  mGetCurrentUser.mockClear();
  mConfirmReg.mockClear();
  mAuthUser.mockClear();
  mGetSession.mockClear();
  mGetUsername.mockClear().mockReturnValue('test@example.com');
  // Do NOT mockClear the constructors - it removes their mockImplementation
  configureAuth({ userPoolId: 'us-east-1_TestPool', clientId: 'testClientId' });
});

describe('configureAuth', () => {
  test('throws when userPoolId is missing', () => {
    expect(() => configureAuth({ clientId: 'abc' })).toThrow('Missing required configuration: userPoolId');
  });
  test('throws when clientId is missing', () => {
    expect(() => configureAuth({ userPoolId: 'x' })).toThrow('Missing required configuration: clientId');
  });
  test('throws with no arguments', () => {
    expect(() => configureAuth()).toThrow('Missing required configuration: userPoolId');
  });
  test('creates CognitoUserPool with correct params', () => {
    configureAuth({ userPoolId: 'us-east-1_Pool', clientId: 'c123' });
    expect(cognito.CognitoUserPool).toHaveBeenCalledWith({ UserPoolId: 'us-east-1_Pool', ClientId: 'c123' });
  });
});

describe('mapAuthError', () => {
  test.each([
    [{ code: 'UsernameExistsException' }, 'An account with this email already exists.'],
    [{ code: 'NotAuthorizedException' }, 'Incorrect email or password.'],
    [{ code: 'UserNotFoundException' }, 'No account found with this email.'],
    [{ code: 'UserNotConfirmedException' }, 'Please confirm your email before signing in.'],
    [{ code: 'Other', message: 'Something went wrong' }, 'Something went wrong'],
    [null, 'An unknown error occurred.'],
    [{}, 'An unexpected error occurred. Please try again.'],
  ])('maps %j correctly', (err, expected) => {
    expect(mapAuthError(err)).toBe(expected);
  });
  test('always returns a non-empty string', () => {
    [null, undefined, {}, { code: 'X' }, { message: 'y' }].forEach((e) => {
      const r = mapAuthError(e);
      expect(typeof r).toBe('string');
      expect(r.length).toBeGreaterThan(0);
    });
  });
});

describe('signUp', () => {
  test('resolves with userConfirmed on success', async () => {
    mSignUp.mockImplementation((e, pw, a, v, cb) => cb(null, { userConfirmed: false }));
    expect(await signUp('a@b.com', 'Pass1!')).toEqual({ userConfirmed: false });
  });
  test('rejects on UsernameExistsException', async () => {
    mSignUp.mockImplementation((e, pw, a, v, cb) => cb({ code: 'UsernameExistsException' }));
    await expect(signUp('a@b.com', 'Pass1!')).rejects.toBe('An account with this email already exists.');
  });
});

describe('confirmSignUp', () => {
  test('resolves on success', async () => {
    mConfirmReg.mockImplementation((c, f, cb) => cb(null, 'SUCCESS'));
    await expect(confirmSignUp('a@b.com', '123456')).resolves.toBeUndefined();
  });
  test('rejects on CodeMismatchException', async () => {
    mConfirmReg.mockImplementation((c, f, cb) => cb({ code: 'CodeMismatchException' }));
    await expect(confirmSignUp('a@b.com', 'x')).rejects.toBe('Invalid confirmation code. Please try again.');
  });
});

describe('signIn', () => {
  test('resolves with idToken and email', async () => {
    mAuthUser.mockImplementation((ad, cbs) => {
      cbs.onSuccess({
        getIdToken: () => ({ getJwtToken: () => 'jwt', decodePayload: () => ({ email: 'a@b.com' }) }),
      });
    });
    expect(await signIn('a@b.com', 'Pass1!')).toEqual({ idToken: 'jwt', email: 'a@b.com' });
  });
  test('rejects on NotAuthorizedException', async () => {
    mAuthUser.mockImplementation((ad, cbs) => cbs.onFailure({ code: 'NotAuthorizedException' }));
    await expect(signIn('a@b.com', 'x')).rejects.toBe('Incorrect email or password.');
  });
  test('rejects on UserNotConfirmedException', async () => {
    mAuthUser.mockImplementation((ad, cbs) => cbs.onFailure({ code: 'UserNotConfirmedException' }));
    await expect(signIn('a@b.com', 'x')).rejects.toBe('Please confirm your email before signing in.');
  });
});

describe('signOut', () => {
  test('calls signOut on current user', () => {
    const mu = { signOut: jest.fn() };
    mGetCurrentUser.mockReturnValue(mu);
    signOut();
    expect(mu.signOut).toHaveBeenCalled();
  });
  test('does nothing when no current user', () => {
    mGetCurrentUser.mockReturnValue(null);
    expect(() => signOut()).not.toThrow();
  });
});

describe('getCurrentSession', () => {
  test('returns session when valid', async () => {
    mGetCurrentUser.mockReturnValue({
      getSession: jest.fn((cb) => cb(null, {
        isValid: () => true,
        getIdToken: () => ({ getJwtToken: () => 'tok', decodePayload: () => ({ email: 'u@e.com' }) }),
      })),
      getUsername: () => 'u@e.com',
    });
    expect(await getCurrentSession()).toEqual({ idToken: 'tok', email: 'u@e.com' });
  });
  test('returns null when no current user', async () => {
    mGetCurrentUser.mockReturnValue(null);
    expect(await getCurrentSession()).toBeNull();
  });
  test('returns null when session invalid', async () => {
    mGetCurrentUser.mockReturnValue({ getSession: jest.fn((cb) => cb(null, { isValid: () => false })) });
    expect(await getCurrentSession()).toBeNull();
  });
  test('returns null on getSession error', async () => {
    mGetCurrentUser.mockReturnValue({ getSession: jest.fn((cb) => cb(new Error('x'))) });
    expect(await getCurrentSession()).toBeNull();
  });
});
