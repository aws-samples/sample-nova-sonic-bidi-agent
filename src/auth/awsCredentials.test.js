const mockSend = jest.fn();

jest.mock('@aws-sdk/client-cognito-identity', () => {
  class MockCognitoIdentityClient {
    constructor() {
      this.send = mockSend;
    }
  }
  return {
    __esModule: true,
    CognitoIdentityClient: MockCognitoIdentityClient,
    GetIdCommand: jest.fn((params) => ({ ...params, _type: 'GetIdCommand' })),
    GetCredentialsForIdentityCommand: jest.fn((params) => ({
      ...params,
      _type: 'GetCredentialsForIdentityCommand',
    })),
  };
});

const { configureCredentials, getCredentials, clearCredentials } = require('./awsCredentials');

const VALID_CONFIG = {
  identityPoolId: 'us-east-1:test-pool-id',
  region: 'us-east-1',
  userPoolId: 'us-east-1_TestPool',
};

const makeMockCredentials = (expiresInMs = 3600 * 1000) => ({
  AccessKeyId: 'AKIAIOSFODNN7EXAMPLE',
  SecretKey: 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
  SessionToken: 'FwoGZXIvYXdzEBYaDH...',
  Expiration: new Date(Date.now() + expiresInMs),
});

function setupSuccessMocks(expiresInMs) {
  const creds = makeMockCredentials(expiresInMs);
  mockSend
    .mockResolvedValueOnce({ IdentityId: 'us-east-1:identity-id' })
    .mockResolvedValueOnce({ Credentials: creds });
  return creds;
}

describe('awsCredentials', () => {
  beforeEach(() => {
    clearCredentials();
    mockSend.mockReset();
  });

  describe('configureCredentials', () => {
    it('stores configuration with valid params', () => {
      expect(() => configureCredentials(VALID_CONFIG)).not.toThrow();
    });

    it('throws when identityPoolId is missing', () => {
      expect(() =>
        configureCredentials({ region: 'us-east-1', userPoolId: 'pool' })
      ).toThrow('Missing required credential configuration: identityPoolId');
    });

    it('throws when region is missing', () => {
      expect(() =>
        configureCredentials({ identityPoolId: 'id', userPoolId: 'pool' })
      ).toThrow('Missing required credential configuration: region');
    });

    it('throws when userPoolId is missing', () => {
      expect(() =>
        configureCredentials({ identityPoolId: 'id', region: 'us-east-1' })
      ).toThrow('Missing required credential configuration: userPoolId');
    });

    it('throws when multiple params are missing', () => {
      expect(() => configureCredentials({})).toThrow(
        'Missing required credential configuration: identityPoolId, region, userPoolId'
      );
    });

    it('throws when called with no arguments', () => {
      expect(() => configureCredentials()).toThrow(
        'Missing required credential configuration'
      );
    });
  });

  describe('getCredentials', () => {
    it('throws if idToken is missing', async () => {
      configureCredentials(VALID_CONFIG);
      await expect(getCredentials()).rejects.toThrow('idToken is required');
      await expect(getCredentials('')).rejects.toThrow('idToken is required');
    });

    it('returns credentials on successful exchange', async () => {
      configureCredentials(VALID_CONFIG);
      const mockCreds = setupSuccessMocks();

      const result = await getCredentials('valid-id-token');

      expect(result).toEqual({
        accessKeyId: mockCreds.AccessKeyId,
        secretAccessKey: mockCreds.SecretKey,
        sessionToken: mockCreds.SessionToken,
        expiration: mockCreds.Expiration,
      });
      expect(mockSend).toHaveBeenCalledTimes(2);
    });

    it('returns cached credentials when not near expiry', async () => {
      configureCredentials(VALID_CONFIG);
      setupSuccessMocks(); // 1 hour from now

      await getCredentials('valid-id-token');
      expect(mockSend).toHaveBeenCalledTimes(2);

      // Second call should use cache — no new send calls
      const result = await getCredentials('valid-id-token');
      expect(mockSend).toHaveBeenCalledTimes(2); // still 2
      expect(result.accessKeyId).toBe('AKIAIOSFODNN7EXAMPLE');
    });

    it('refreshes credentials when within 5-minute buffer', async () => {
      configureCredentials(VALID_CONFIG);
      // Credentials expiring in 4 minutes (within 5-min buffer)
      setupSuccessMocks(4 * 60 * 1000);

      await getCredentials('valid-id-token');
      expect(mockSend).toHaveBeenCalledTimes(2);

      // Second call should refresh since within buffer
      const freshCreds = setupSuccessMocks(3600 * 1000);
      const result = await getCredentials('valid-id-token');
      expect(mockSend).toHaveBeenCalledTimes(4); // 2 original + 2 refresh
      expect(result.expiration).toEqual(freshCreds.Expiration);
    });

    it('throws descriptive error for NotAuthorizedException', async () => {
      configureCredentials(VALID_CONFIG);
      mockSend.mockRejectedValueOnce(
        Object.assign(new Error('Not authorized'), { name: 'NotAuthorizedException' })
      );

      await expect(getCredentials('expired-token')).rejects.toThrow(
        'Not authorized. Your session may have expired.'
      );
    });

    it('throws descriptive error for ResourceNotFoundException', async () => {
      configureCredentials(VALID_CONFIG);
      mockSend.mockRejectedValueOnce(
        Object.assign(new Error('Not found'), { name: 'ResourceNotFoundException' })
      );

      await expect(getCredentials('token')).rejects.toThrow(
        'Identity Pool not found'
      );
    });

    it('throws descriptive error for generic errors', async () => {
      configureCredentials(VALID_CONFIG);
      mockSend.mockRejectedValueOnce(new Error('Something went wrong'));

      await expect(getCredentials('token')).rejects.toThrow('Something went wrong');
    });

    it('clears cache on error so next call fetches fresh', async () => {
      configureCredentials(VALID_CONFIG);
      // Use credentials expiring in 3 minutes (within buffer) so next call triggers refresh
      setupSuccessMocks(3 * 60 * 1000);

      // First call succeeds
      await getCredentials('valid-id-token');
      expect(mockSend).toHaveBeenCalledTimes(2);

      // Second call tries to refresh but fails
      mockSend.mockRejectedValueOnce(new Error('fail'));
      await expect(getCredentials('token')).rejects.toThrow();

      // Third call should fetch fresh (cache was cleared on error)
      setupSuccessMocks();
      const result = await getCredentials('token');
      expect(result.accessKeyId).toBe('AKIAIOSFODNN7EXAMPLE');
    });
  });

  describe('clearCredentials', () => {
    it('clears cached credentials so next call fetches fresh ones', async () => {
      configureCredentials(VALID_CONFIG);
      setupSuccessMocks();

      await getCredentials('token');
      expect(mockSend).toHaveBeenCalledTimes(2);

      clearCredentials();

      // After clearing, next call should fetch again
      setupSuccessMocks();
      await getCredentials('token');
      expect(mockSend).toHaveBeenCalledTimes(4);
    });
  });
});
