import {
  authenticatedApiCalls,
  OPTIMIZE_TIMEOUT_MESSAGE,
  OPTIMIZE_TIMEOUT_MS,
} from './api';

const CONF_SERVER = 'https://conf.example';
const ORG = 'org-uuid';

const jsonResponse = (status: number, body: unknown) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    json: async () => body,
  } as unknown as Response);

const htmlResponse = (status: number) =>
  ({
    ok: false,
    status,
    headers: { get: () => 'text/html' },
    json: async () => {
      throw new Error('not json');
    },
  } as unknown as Response);

// A fetch that never answers on its own and rejects like the browser does
// when its AbortSignal fires.
const hangingFetch = () =>
  jest.fn((_url: string, init: RequestInit) => {
    return new Promise<Response>((_resolve, reject) => {
      init.signal?.addEventListener('abort', () => {
        const err = new Error('The operation was aborted.');
        err.name = 'AbortError';
        reject(err);
      });
    });
  });

const optimize = () =>
  authenticatedApiCalls.optimizeStudy({
    studySlug: 'my-study',
    accessToken: 'auth0-jwt',
  });

beforeEach(() => {
  process.env.REACT_APP_CONF_SERVER_URL = CONF_SERVER;
  sessionStorage.setItem('current-vlab-org', ORG);
});

afterEach(() => {
  jest.useRealTimers();
});

describe('optimizeStudy', () => {
  it('calls the conf server and returns the planned instructions', async () => {
    const data = [{ node: 'adset', action: 'update', params: {}, id: '1' }];
    const fetchMock = jest.fn().mockResolvedValue(jsonResponse(200, { data }));
    global.fetch = fetchMock;

    const res = await optimize();

    expect(fetchMock.mock.calls[0][0]).toBe(`${CONF_SERVER}/${ORG}/optimize/my-study`);
    expect(res.data).toEqual(data);
  });

  it('keeps waiting well past the default 30s timeout', async () => {
    jest.useFakeTimers();
    const fetchMock = hangingFetch();
    global.fetch = fetchMock as any;

    let settled = false;
    const pending = optimize().finally(() => {
      settled = true;
    });
    pending.catch(() => {});

    jest.advanceTimersByTime(OPTIMIZE_TIMEOUT_MS - 1000);
    await Promise.resolve();

    expect(settled).toBe(false);
    const signal = (fetchMock.mock.calls[0][1] as RequestInit).signal!;
    expect(signal.aborted).toBe(false);
  });

  it('outlasts adopt (300s) so the server answers before the browser gives up', () => {
    expect(OPTIMIZE_TIMEOUT_MS).toBeGreaterThan(300_000);
  });

  it('says the run may still be completing when the browser times out', async () => {
    jest.useFakeTimers();
    global.fetch = hangingFetch() as any;

    const pending = optimize();
    jest.advanceTimersByTime(OPTIMIZE_TIMEOUT_MS);

    await expect(pending).rejects.toThrow(OPTIMIZE_TIMEOUT_MESSAGE);
    expect(OPTIMIZE_TIMEOUT_MESSAGE).toMatch(/may still be completing/);
  });

  it.each([
    ['adopt', jsonResponse(504, { detail: 'Operation timed out after 300 seconds' })],
    ['ingress-nginx', htmlResponse(504)],
  ])('treats a 504 from %s as a timeout, not a generic failure', async (_, response) => {
    global.fetch = jest.fn().mockResolvedValue(response);

    await expect(optimize()).rejects.toThrow(OPTIMIZE_TIMEOUT_MESSAGE);
  });

  it("passes adopt's own error message through for other failures", async () => {
    global.fetch = jest
      .fn()
      .mockResolvedValue(jsonResponse(429, { detail: 'Facebook is rate limiting' }));

    await expect(optimize()).rejects.toThrow('Facebook is rate limiting');
  });
});

describe('other requests', () => {
  it('still abort at 30s with their own message', async () => {
    jest.useFakeTimers();
    global.fetch = hangingFetch() as any;

    const pending = authenticatedApiCalls.fetchStudyErrors({
      studySlug: 'my-study',
      accessToken: 'auth0-jwt',
    });
    jest.advanceTimersByTime(30_000);

    await expect(pending).rejects.toThrow('Could not fetch study errors');
  });
});
