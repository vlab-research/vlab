import { ApiResponse, PaginatedApiResponse } from './api';
import { GlobalFormData, LocalFormData } from './conf';

export interface StudiesApiResponse
  extends PaginatedApiResponse<StudyResource[]> {}

export interface StudiesApiResponse
  extends PaginatedApiResponse<StudyResource[]> {}

export interface StudyApiResponse extends ApiResponse<StudyResource> {}

export interface StudyConfApiResponse extends ApiResponse<StudyConfData> {}

export interface CreateStudyApiResponse extends ApiResponse<StudyResource> {}

export interface CreateStudyConfApiResponse
  extends ApiResponse<StudyConfData> {}

export type OptimizeRunStatus = 'Requested' | 'Processing' | 'Finished' | 'Failed';

// One queued plan of a study (adopt/adopt/server/optimize_runs.py).
export interface OptimizeRun {
  id: string;
  status: OptimizeRunStatus;
  attempts: number;
  created_at: string;
  claimed_at: string | null;
  finished_at: string | null;
  age_seconds: number;
  instructions: OptimizeInstruction[] | null;
  error: { status: number; detail: string } | null;
}

export interface OptimizeRunApiResponse extends ApiResponse<OptimizeRun | null> {}

export interface RunInstructionApiResponse
  extends ApiResponse<RunInstructionResult> {}


export interface CreateApiKeyResponse
  extends ApiResponse<CreateApiKeyResponseData> {}

// TODO: is this right? improve and make more meaningful?
export interface RunInstructionResult {
  timestamp: string;
  node: string;
  action: string;
  params: any;
  id: string | null;
}

export interface OptimizeInstruction {
  node: string;
  action: string;
  params: any;
  id: string | null;
}

export interface CreateApiKeyResponseData {
  name: string;
  id: string;
  token: string;
  scopes: string[];
  expires_at: string;
}

export type StudyConfData = GlobalFormData;
export type SingleStudyConf = LocalFormData;

export interface StudyResource {
  id: string;
  name: string;
  slug: string;
  createdAt: number;
}

export interface StudySegmentsProgressApiResponse
  extends ApiResponse<
    {
      segments: StudySegmentProgressResource[];
      datetime: number;
    }[]
  > {}

// New API response types for respondents over time
export interface SegmentParticipantsData {
  id: string;
  participants: number;
}

export interface RespondentsTimePointData {
  datetime: number;
  totalParticipants: number;
  segments: SegmentParticipantsData[];
}

export interface RespondentsOverTimeApiResponse extends ApiResponse<RespondentsTimePointData[]> {}

// Cost over time types
export interface CostTimePointData {
  datetime: number;
  cumulativeSpend: number;
  cumulativeRespondents: number;
  marginalCost: number | null;
  newRespondents: number;
  dailySpend: number;
}

export interface CostOverTimeApiResponse extends ApiResponse<CostTimePointData[]> {}

export interface StudyProgressResource {
  id: string;
  datetime: number;
  desiredParticipants: number | null;
  currentParticipants: number;
  expectedParticipants: number;
  currentAverageDeviation: number;
  expectedAverageDeviation: number;
}

export interface StudySegmentProgressResource {
  id: string;
  name: string;
  datetime: number;
  currentBudget: number;
  desiredPercentage: number;
  currentPercentage: number;
  expectedPercentage: number;
  desiredParticipants: number | null;
  expectedParticipants: number;
  currentParticipants: number;
  currentPricePerParticipant: number;
  percentageDeviationFromGoal: number;
}

export interface Org {
  name: string;
  id: string;
}

export interface CreateUserApiResponse
  extends ApiResponse<{
    id: string;
    orgs: Org[];
  }> {}


// adopt's Meta proxy response (adopt/adopt/server/meta.py `paged_get`).
interface PaginatedFacebookResponse<Data> {
  data: Data;
  paging: {
    after: string | null;
    truncated: boolean;
    pages_fetched: number;
  };
}

export interface AdAccount {
  account_id: string;
  id: string;
  name: string;
}

export interface Campaign {
  id: string;
  name: string;
}

export interface Adset {
  id: string;
  name: string;
  targeting: any;
}

export interface Ad {
  id: string;
  name: string;
  actor_id: any;
  asset_feed_spec: any;
  degrees_of_freedom_spec: any;
  effective_instagram_media_id: any;
  effective_instagram_story_id: any;
  effective_object_story_id: any;
  instagram_actor_id: any;
  instagram_user_id: any;
  object_story_spec: any;
  thumbnail_url: any;
}

export interface AdsApiResponse extends PaginatedFacebookResponse<Ad[]> {}

export interface AdAccountsApiResponse extends PaginatedFacebookResponse<AdAccount[]> {}

export interface CampaignsApiResponse extends PaginatedFacebookResponse<Campaign[]> {}

export interface AdsetsApiResponse extends PaginatedFacebookResponse<Adset[]> {}

export interface CurrentDataRow {
  user_id: string;
  variable: string;
  value: number | string;
  timestamp: string;
}

export interface CurrentDataApiResponse extends ApiResponse<CurrentDataRow[]> {}

export interface StudyError {
  source: string;
  fingerprint: string;
  severity: 'error' | 'warning' | string;
  message: string;
  details: Record<string, any> | null;
  last_seen: string;
  first_seen: string;
}

export interface StudyErrorsApiResponse {
  errors: StudyError[];
}

// The study's ad -> stratum mapping, rendered as a table by adopt's
// csv_export from the same definition the CSV file is written from — so the
// table and a file saved seconds later cannot disagree about the columns.
export interface AdAttributionsTable {
  columns: string[];
  rows: Record<string, string>[];
}

export interface AdAttributionsApiResponse
  extends ApiResponse<AdAttributionsTable> {}

export interface RecruitmentStatsRow {
  spend: number;
  frequency: number;
  reach: number;
  cpm: number;
  unique_clicks: number;
  unique_ctr: number;
  respondents: number;
  price_per_respondent: number;
  incentive_cost: number;
  total_cost: number;
  conversion_rate: number;
}

export interface RecruitmentStatsApiResponse extends ApiResponse<{
  [stratumId: string]: RecruitmentStatsRow;
}> {}

export interface UseStudyReturn {
  name: string;
  currentProgress: StudyProgressResource;
  progressOverTime: StudyProgressResource[];
  currentSegmentsProgress: StudySegmentProgressResource[];
  recruitmentStats: {
    [stratumId: string]: RecruitmentStatsRow;
  };
  recruitmentStatsIsLoading: boolean;
  costOverTime: CostTimePointData[];
  costOverTimeIsLoading: boolean;
  respondentsOverTimeIsLoading: boolean;
  dataIsLoading: boolean;
  totalSpent: number;
  avgCostPerParticipant: number;
  isLoading: boolean;
  anyErrorDuringLoading: boolean;
  refetch: () => Promise<any>;
}
