import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';
import { OptimizeRun, OptimizeRunApiResponse } from '../../../types/study';

export const isActive = (run: OptimizeRun | null | undefined): boolean =>
  !!run && (run.status === 'Requested' || run.status === 'Processing');

// A finished plan is a snapshot of Facebook when it ran; one older than this is
// not shown again on reload, so nobody applies a stale plan by accident.
export const RESUME_FINISHED_SECONDS = 30 * 60;

export const shouldResume = (run: OptimizeRun | null | undefined): boolean =>
  !!run && (isActive(run) || run.age_seconds <= RESUME_FINISHED_SECONDS);

// Poll quickly while a run is young, then back off: runs take a minute or
// two, and a forgotten tab should not hit the server every two seconds.
export const pollDelayMs = (run: OptimizeRun): number => {
  if (run.age_seconds < 20) return 2000;
  if (run.age_seconds < 60) return 3000;
  if (run.age_seconds < 180) return 5000;
  return 10000;
};

const runKey = (studySlug: string, runId: string | null) => [
  'optimizeRun',
  studySlug,
  runId ?? 'latest',
];

const useOptimizeRun = (studySlug: string) => {
  const queryClient = useQueryClient();
  const { startOptimizeRun, fetchOptimizeRun, fetchLatestOptimizeRun } =
    useAuthenticatedApi();
  const [runId, setRunId] = useState<string | null>(null);

  // What a reloaded page picks up: the study's run still going, or one that
  // finished recently.
  const latest = useQuery<OptimizeRunApiResponse, Error>(
    runKey(studySlug, null),
    () => fetchLatestOptimizeRun({ studySlug }),
    {
      enabled: runId === null,
      retry: false,
      refetchOnWindowFocus: false,
      onSuccess: res => {
        if (res.data && shouldResume(res.data)) setRunId(res.data.id);
      },
    }
  );

  const poll = useQuery<OptimizeRunApiResponse, Error>(
    runKey(studySlug, runId),
    () => fetchOptimizeRun({ studySlug, runId: runId as string }),
    {
      enabled: runId !== null,
      refetchOnWindowFocus: false,
      refetchInterval: res =>
        res?.data && isActive(res.data) ? pollDelayMs(res.data) : false,
    }
  );

  const start = useMutation<OptimizeRunApiResponse, Error, void>(
    () => startOptimizeRun({ studySlug }),
    {
      onSuccess: res => {
        if (!res.data) return;
        queryClient.setQueryData(runKey(studySlug, res.data.id), res);
        setRunId(res.data.id);
      },
    }
  );

  const run = runId ? poll.data?.data ?? null : null;

  let error: string | null = null;
  if (start.error) {
    error = start.error.message;
  } else if (run?.status === 'Failed') {
    error = run.error?.detail ?? 'Optimize failed.';
  } else if (poll.error) {
    error =
      `${poll.error.message} The run may still be going: click Optimize or ` +
      'reload the page in a minute to check on it.';
  }

  return {
    start: () => start.mutate(),
    run,
    isStarting: start.isLoading,
    // Unknown once polling fails. Optimize is enabled again then: starting a
    // run while one is active returns that run, so it doubles as "check again".
    isActive: start.isLoading || (isActive(run) && !poll.error),
    isLoadingLatest: latest.isLoading,
    instructions: run?.status === 'Finished' ? run.instructions ?? [] : null,
    error,
  };
};

export default useOptimizeRun;
