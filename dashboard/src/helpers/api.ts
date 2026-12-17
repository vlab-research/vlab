import { fetchWithTimeout } from './http';
import {
  CreateApiKeyResponse,
  CampaignsApiResponse,
  AdsApiResponse,
  AdAccountsApiResponse,
  AdsetsApiResponse,
  CreateStudyApiResponse,
  CreateStudyConfApiResponse,
  CreateUserApiResponse,
  StudiesApiResponse,
  StudyApiResponse,
  StudyConfApiResponse,
  OptimizeStudyApiResponse,
  RunInstructionApiResponse,
  StudyConfData,
  SingleStudyConf,
  StudySegmentsProgressApiResponse,
  AdAttributionsApiResponse,
  CurrentDataApiResponse,
  StudyErrorsApiResponse,
  RecruitmentStatsApiResponse,
  RespondentsOverTimeApiResponse,
  CostOverTimeApiResponse,
} from '../types/study';

import { CopyFromConf } from '../types/conf';
import { Cursor } from '../types/api';
import {
  AccountsApiResponse,
  AccountApiResponse,
  ApiKeysApiResponse,
  ConnectedAccount,
  CreateAccountApiResponse,
} from '../types/account';

/**
 * TODO:
 *  Create ApiError and TimeoutError which will be useful to have
 *    when reporting to Sentry or a similar service.
 */

const orgPrefix = () => sessionStorage.getItem('current-vlab-org');

const fetchStudies = ({
  studiesPerPage,
  cursor,
  defaultErrorMessage,
  accessToken,
}: {
  studiesPerPage: number;
  cursor: Cursor;
  defaultErrorMessage: string;
  accessToken: string;
}) => {
  // TODO: make general (move to useAuthenticatedAPI) -
  //       automatically remove null/undefined params
  //       which requires changing the current method
  //       of declaring the function params/defaults
  const route = `/${orgPrefix()}/studies`;
  const params: any = { number: studiesPerPage };
  if (cursor) {
    params['cursor'] = cursor;
  }
  const q = new URLSearchParams(params).toString();
  const path = `${route}?${q}`;

  return apiRequest<StudiesApiResponse>(path, {
    defaultErrorMessage,
    accessToken,
  });
};

const fetchStudy = ({
  slug,
  accessToken,
}: {
  slug: string;
  accessToken: string;
}) =>
  apiRequest<StudyApiResponse>(`/${orgPrefix()}/studies/${slug}`, {
    accessToken,
  }).then(({ data }) => data);

// Old Go API - used for segment table and other components
const fetchStudySegmentsProgress = ({
  slug,
  accessToken,
}: {
  slug: string;
  accessToken: string;
}) =>
  apiRequest<StudySegmentsProgressApiResponse>(
    `/${orgPrefix()}/studies/${slug}/segments-progress`,
    { accessToken }
  );

// New Adopt Server API - used for participants over time chart
const fetchRespondentsOverTime = ({
  slug,
  accessToken,
}: {
  slug: string;
  accessToken: string;
}) =>
  apiRequest<RespondentsOverTimeApiResponse>(
    `/${orgPrefix()}/studies/${slug}/segments-progress`,
    {
      accessToken,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );

const fetchCostOverTime = ({
  slug,
  accessToken,
}: {
  slug: string;
  accessToken: string;
}) =>
  apiRequest<CostOverTimeApiResponse>(
    `/${orgPrefix()}/studies/${slug}/cost-over-time`,
    {
      accessToken,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );

const createUser = ({ accessToken }: { accessToken: string }) => {
  const userCreatedStatusCode = 201;
  const userAlreadyExistsStatusCode = 200;

  return apiRequest<CreateUserApiResponse>('/users', {
    accessToken,
    method: 'POST',
    expectedStatusCodes: [userCreatedStatusCode, userAlreadyExistsStatusCode],
  });
};

const createFacebookAccount = ({
  accessToken,
  code,
}: {
  accessToken: string;
  code: string;
}) => {
  return apiRequest<AccountApiResponse>('/facebook/token', {
    accessToken,
    method: 'POST',
    expectedStatusCodes: [201],
    body: { code },
  });
};

const createStudy = ({
  name,
  accessToken,
}: {
  name: string;
  accessToken: string;
}) =>
  apiRequest<CreateStudyApiResponse>(`/${orgPrefix()}/studies`, {
    accessToken,
    method: 'POST',
    body: { name },
  });

const createStudyConf = ({
  data,
  confType,
  studySlug,
  accessToken,
}: {
  data: SingleStudyConf;
  confType: string;
  studySlug: string;
  accessToken: string;
}) =>

  apiRequest<CreateStudyConfApiResponse>(
    `/${orgPrefix()}/studies/${studySlug}/confs/${confType}`,
    {
      accessToken,
      method: 'POST',
      body: data,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );


const copyConfs = ({
  data,
  studySlug,
  accessToken,
}: {
  data: CopyFromConf;
  studySlug: string;
  accessToken: string;
}) =>

  apiRequest<StudyConfApiResponse>(
    `/${orgPrefix()}/studies/${studySlug}/copy-from`,
    {
      accessToken,
      method: 'POST',
      body: data,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );

const deleteDestination = ({
  data,
  studySlug,
  accessToken,
}: {
  data: StudyConfData;
  studySlug: string;
  accessToken: string;
}) =>
  apiRequest<CreateStudyConfApiResponse>(
    `/${orgPrefix()}/studies/${studySlug}/conf`,
    {
      accessToken,
      method: 'POST',
      body: data,
    }
  );

const fetchStudyConf = ({
  studySlug,
  accessToken,
}: {
  studySlug: string;
  accessToken: string;
}) =>
  apiRequest<StudyConfApiResponse>(
    `/${orgPrefix()}/studies/${studySlug}/confs`,
    {
      accessToken,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  ).then(({ data }) => data);

const fetchAccounts = ({
  defaultErrorMessage,
  accessToken,
  type,
}: {
  defaultErrorMessage: string;
  accessToken: string;
  type?: string;
}) =>
  apiRequest<AccountsApiResponse>(`/accounts`, {
    defaultErrorMessage,
    queryParams: type ? { type } : undefined,
    accessToken,
  }).then(({ data }) => data);


const createAccount = ({
  name,
  authType,
  connectedAccount,
  accessToken,
}: {
  name: string;
  authType: string;
  connectedAccount: ConnectedAccount;
  accessToken: string;
}) =>
  apiRequest<CreateAccountApiResponse>('/accounts', {
    accessToken,
    method: 'POST',
    body: { name, authType, connectedAccount },
  });

const deleteAccount = ({
  name,
  authType,
  accessToken,
}: {
  name: string;
  authType: string;
  accessToken: string;
}) =>
  apiRequest<void>('/accounts', {
    accessToken,
    method: 'DELETE',
    body: { name, authType },
  });


const generateApiKey = ({
  name,
  scopes,
  accessToken,
}: {
  name: string;
  scopes: string[];
  accessToken: string;
}) =>
  apiRequest<CreateApiKeyResponse>(
    `/users/api-keys`,
    {
      accessToken,
      method: 'POST',
      // Scopes are required on the server: full access is an explicit '*',
      // never an omission. The response is the only place the token exists.
      body: { name, scopes },
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );


const fetchApiKeys = ({
  accessToken,
  includeRevoked = false,
  defaultErrorMessage = 'Could not fetch your API keys',
}: {
  accessToken: string;
  includeRevoked?: boolean;
  defaultErrorMessage?: string;
}) =>
  apiRequest<ApiKeysApiResponse>(
    includeRevoked ? `/users/api-keys?include_revoked=true` : `/users/api-keys`,
    {
      accessToken,
      defaultErrorMessage,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  ).then(({ data }) => data.keys);


const rotateApiKey = ({
  id,
  accessToken,
}: {
  id: string;
  accessToken: string;
}) =>
  apiRequest<CreateApiKeyResponse>(`/users/api-keys/${id}/rotate`, {
    accessToken,
    method: 'POST',
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });


const revokeApiKey = ({ id, accessToken }: { id: string; accessToken: string }) =>
  apiRequest<void>(`/users/api-keys/${id}`, {
    accessToken,
    method: 'DELETE',
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });


// An optimize run reads the study's whole Meta state and rebuilds its reports,
// which takes minutes. adopt gives up at 300s (async_timeout) and the conf
// ingress at 330s (devops/values), so waiting past 300s lets adopt's own 504
// arrive instead of the browser aborting first.
export const OPTIMIZE_TIMEOUT_MS = 320_000;

export const OPTIMIZE_TIMEOUT_MESSAGE =
  'Optimize did not answer within 5 minutes. The run may still be completing ' +
  'on the server. Nothing has been changed on Meta: wait a few minutes and ' +
  'click Optimize again.';

const optimizeStudy = ({
  studySlug,
  accessToken,
}: {
  studySlug: string;
  accessToken: string;
}) =>

  apiRequest<OptimizeStudyApiResponse>(
    `/${orgPrefix()}/optimize/${studySlug}`,
    {
      accessToken,
      method: 'GET',
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
      timeout: OPTIMIZE_TIMEOUT_MS,
      timeoutErrorMessage: OPTIMIZE_TIMEOUT_MESSAGE,
      defaultErrorMessage: 'Optimize failed.',
    }
  );


const runInstruction = ({
  studySlug,
  accessToken,
  instruction,
}: {
  studySlug: string;
  accessToken: string;
  instruction: any;
}) =>

  apiRequest<RunInstructionApiResponse>(
    `/${orgPrefix()}/optimize/${studySlug}/instruction`,
    {
      accessToken,
      method: 'POST',
      body: instruction,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );


const apiRequest = async <ApiResponse>(
  path: string,
  {
    defaultErrorMessage = 'Something went wrong.',
    method = 'GET',
    accessToken = '',
    body,
    queryParams,
    expectedStatusCodes,
    baseURL,
    timeout = 30000,
    timeoutErrorMessage,
  }: {
    defaultErrorMessage?: string;
    method?: 'GET' | 'POST' | 'DELETE';
    accessToken: string;
    body?: object;
    queryParams?: any;
    expectedStatusCodes?: number[];
    baseURL?: string;
    timeout?: number;
    // Shown when the browser or a gateway (504) gives up waiting, neither of
    // which says whether the server-side work finished.
    timeoutErrorMessage?: string;
  }
) => {
  const requestBody = body ? JSON.stringify(body) : undefined;
  const requestHeaders: HeadersInit = {
    Authorization: `Bearer ${accessToken}`,
  };
  if (requestBody) {
    requestHeaders['Content-Type'] = 'application/json';
  }
  if (queryParams) {
    const q = new URLSearchParams(queryParams).toString()
    path = `${path}?${q}`;
  }
  try {
    const response = await fetchWithTimeout(path, {
      timeout,
      headers: requestHeaders,
      baseURL,
      method,
      body: requestBody,
    });

    const isExpectedResponse = expectedStatusCodes
      ? expectedStatusCodes.includes(response.status)
      : response.ok;

    if (response.status === 504 && timeoutErrorMessage) {
      throw new Error(timeoutErrorMessage);
    }

    if (!isExpectedResponse) {
      throw new Error(await getErrorMessageFor(response, defaultErrorMessage));
    }

    // 204 is no content so we just return an empty type
    if (response.status === 204) {
      return {} as Promise<ApiResponse>;
    }

    return response.json() as Promise<ApiResponse>;
  } catch (err: any) {
    if (err.name === 'AbortError') {
      throw new Error(timeoutErrorMessage ?? defaultErrorMessage);
    }

    throw err;
  }
};

interface MetaListParams {
  limit: number;
  cursor: Cursor;
  // The name of the Facebook credential to read with, i.e. the value that goes
  // in a study's `general.credentials_key`. Required by adopt only when the
  // user has more than one Facebook credential.
  credentialsKey?: string;
  accessToken: string;
  defaultErrorMessage: string;
}

// Meta is read through adopt's proxy (adopt/adopt/server/meta.py), which uses
// the stored Facebook token server-side: the token never reaches the browser.
// adopt follows Graph's cursors itself, so `paging.after` is only set when it
// stopped at its page cap.
const metaRequest = <ApiResponse>(
  resource: string,
  {
    limit,
    cursor,
    credentialsKey,
    accessToken,
    defaultErrorMessage,
  }: MetaListParams,
  extraParams: Record<string, string> = {}
) => {
  const queryParams: Record<string, string> = {
    ...extraParams,
    limit: String(limit),
  };
  if (credentialsKey) {
    queryParams['credentials_key'] = credentialsKey;
  }
  if (cursor) {
    queryParams['after'] = cursor;
  }

  return apiRequest<ApiResponse>(`/${orgPrefix()}/meta/${resource}`, {
    queryParams,
    accessToken,
    defaultErrorMessage,
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });
};

export const fetchAdAccounts = (params: MetaListParams) =>
  metaRequest<AdAccountsApiResponse>('adaccounts', params);

export const fetchCampaigns = ({
  accountNumber,
  ...params
}: MetaListParams & { accountNumber: string }) =>
  metaRequest<CampaignsApiResponse>('campaigns', params, {
    account: accountNumber,
  });

export const fetchAdsets = ({
  campaign,
  ...params
}: MetaListParams & { campaign: string }) =>
  metaRequest<AdsetsApiResponse>('adsets', params, { campaign });

export const fetchAds = ({
  campaign,
  ...params
}: MetaListParams & { campaign: string }) =>
  metaRequest<AdsApiResponse>('ads', params, { campaign });

const getErrorMessageFor = async (
  errorResponse: Response,
  defaultErrorMessage: string
): Promise<string> => {
  const containsJSON = errorResponse.headers
    .get('content-type')
    ?.includes('application/json');

  if (!containsJSON) {
    return defaultErrorMessage;
  }

  const responseBody = await errorResponse.json();

  if (errorResponse.status === 422) {
    return "There was an error with the data submitted. Please check your information and try again or contact your administrator"
  }

  // The Go api answers with {error: {message, code}}; adopt with {detail: …},
  // where detail is a string or, for Meta rejections, {message, meta_error}.
  return (
    responseBody.error?.message ||
    (typeof responseBody.error === 'string' ? responseBody.error : '') ||
    (typeof responseBody.detail === 'string' ? responseBody.detail : '') ||
    responseBody.detail?.message ||
    defaultErrorMessage
  );
};

export const fetchCurrentData = ({
  studySlug,
  accessToken,
  defaultErrorMessage = 'Could not fetch current data',
}: {
  studySlug: string;
  accessToken: string;
  defaultErrorMessage?: string;
}) => {
  const path = `/${orgPrefix()}/optimize/${studySlug}/current-data`;

  return apiRequest<CurrentDataApiResponse>(path, {
    accessToken,
    queryParams: { study_slug: studySlug },
    defaultErrorMessage,
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });
};

export const fetchStudyErrors = ({
  studySlug,
  accessToken,
  defaultErrorMessage = 'Could not fetch study errors',
}: {
  studySlug: string;
  accessToken: string;
  defaultErrorMessage?: string;
}) => {
  const path = `/${orgPrefix()}/optimize/${studySlug}/errors`;

  return apiRequest<StudyErrorsApiResponse>(path, {
    accessToken,
    defaultErrorMessage,
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });
};

export const fetchAdAttributions = ({
  studySlug,
  accessToken,
  defaultErrorMessage = 'Could not fetch ad attributions',
}: {
  studySlug: string;
  accessToken: string;
  defaultErrorMessage?: string;
}) => {
  const path = `/${orgPrefix()}/studies/${studySlug}/ad-attributions`;

  return apiRequest<AdAttributionsApiResponse>(path, {
    accessToken,
    defaultErrorMessage,
    baseURL: process.env.REACT_APP_CONF_SERVER_URL,
  });
};

const fetchStudyRecruitmentStats = ({
  slug,
  accessToken,
}: {
  slug: string;
  accessToken: string;
}) =>
  apiRequest<RecruitmentStatsApiResponse>(
    `/${orgPrefix()}/studies/${slug}/recruitment-stats`,
    { 
      accessToken,
      baseURL: process.env.REACT_APP_CONF_SERVER_URL,
    }
  );

export const authenticatedApiCalls = {
  generateApiKey,
  fetchApiKeys,
  rotateApiKey,
  revokeApiKey,
  optimizeStudy,
  runInstruction,
  fetchStudies,
  fetchStudy,
  fetchStudySegmentsProgress,
  fetchRespondentsOverTime,
  fetchCostOverTime,
  createUser,
  createStudy,
  createStudyConf,
  deleteDestination,
  fetchStudyConf,
  fetchAccounts,
  createAccount,
  deleteAccount,
  createFacebookAccount,
  copyConfs,
  fetchCurrentData,
  fetchStudyErrors,
  fetchAdAttributions,
  fetchStudyRecruitmentStats,
  fetchAdAccounts,
  fetchCampaigns,
  fetchAdsets,
  fetchAds,
};
