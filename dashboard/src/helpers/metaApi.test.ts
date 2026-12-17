import { fetchAdAccounts, fetchAds, fetchAdsets, fetchCampaigns } from './api';
import { Cursor } from '../types/api';

const CONF_SERVER = 'https://conf.example';
const ORG = 'org-uuid';

const jsonResponse = (status: number, body: unknown) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    json: async () => body,
  } as unknown as Response);

const base = {
  limit: 100,
  cursor: null as Cursor,
  accessToken: 'auth0-jwt',
  defaultErrorMessage: 'default error',
};

let fetchMock: jest.Mock;

beforeEach(() => {
  process.env.REACT_APP_CONF_SERVER_URL = CONF_SERVER;
  sessionStorage.setItem('current-vlab-org', ORG);
  fetchMock = jest.fn().mockResolvedValue(
    jsonResponse(200, {
      data: [{ id: '1', name: 'x' }],
      paging: { after: null, truncated: false, pages_fetched: 1 },
    })
  );
  global.fetch = fetchMock;
});

const calledUrl = () => new URL(fetchMock.mock.calls[0][0]);
const calledInit = () => fetchMock.mock.calls[0][1] as RequestInit;

describe('Meta fetchers go through adopt, never Graph', () => {
  it('fetchAdAccounts calls the adopt proxy with the Auth0 bearer', async () => {
    const res = await fetchAdAccounts({ ...base, credentialsKey: 'Facebook' });

    const url = calledUrl();
    expect(url.origin).toBe(CONF_SERVER);
    expect(url.pathname).toBe(`/${ORG}/meta/adaccounts`);
    expect(url.searchParams.get('credentials_key')).toBe('Facebook');
    expect(url.searchParams.get('limit')).toBe('100');
    expect(url.searchParams.has('access_token')).toBe(false);
    expect(url.searchParams.has('after')).toBe(false);
    expect((calledInit().headers as any).Authorization).toBe('Bearer auth0-jwt');
    expect(res.data).toEqual([{ id: '1', name: 'x' }]);
  });

  it('fetchCampaigns passes the ad account and resume cursor', async () => {
    await fetchCampaigns({
      ...base,
      cursor: 'abc',
      credentialsKey: 'Facebook',
      accountNumber: '12345',
    });

    const url = calledUrl();
    expect(url.pathname).toBe(`/${ORG}/meta/campaigns`);
    expect(url.searchParams.get('account')).toBe('12345');
    expect(url.searchParams.get('after')).toBe('abc');
  });

  it('fetchAdsets and fetchAds address the campaign', async () => {
    await fetchAdsets({ ...base, credentialsKey: 'Facebook', campaign: '777' });
    await fetchAds({ ...base, credentialsKey: 'Facebook', campaign: '777' });

    const [adsets, ads] = fetchMock.mock.calls.map(c => new URL(c[0]));
    expect(adsets.pathname).toBe(`/${ORG}/meta/adsets`);
    expect(adsets.searchParams.get('campaign')).toBe('777');
    expect(ads.pathname).toBe(`/${ORG}/meta/ads`);
    expect(ads.searchParams.get('campaign')).toBe('777');
  });

  it('omits credentials_key when none is known, letting adopt pick the only one', async () => {
    await fetchAdAccounts({ ...base, credentialsKey: undefined });
    expect(calledUrl().searchParams.has('credentials_key')).toBe(false);
  });

  it("surfaces Meta's rejection message from adopt's structured detail", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(400, {
        detail: {
          message: 'Meta rejected the request: Error validating access token',
          meta_error: { code: 190 },
        },
      })
    );
    await expect(fetchAdAccounts({ ...base })).rejects.toThrow(
      'Meta rejected the request: Error validating access token'
    );
  });

  it("surfaces adopt's string detail", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(409, { detail: 'more than one Facebook credential' })
    );
    await expect(fetchAdAccounts({ ...base })).rejects.toThrow(
      'more than one Facebook credential'
    );
  });
});
