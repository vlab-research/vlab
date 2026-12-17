import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider, setLogger } from 'react-query';
import Optimize, { formatElapsed } from './Optimize';
import useAuthenticatedApi from '../../../../hooks/useAuthenticatedApi';
import {
  pollDelayMs,
  shouldResume,
  RESUME_FINISHED_SECONDS,
} from '../../hooks/useOptimizeRun';
import { OptimizeRun } from '../../../../types/study';

jest.mock('react-router-dom', () => ({
  useParams: () => ({ studySlug: 'my-study' }),
}));
jest.mock('../../../../hooks/useAuthenticatedApi');
jest.mock('./Instruction', () => () => <div data-testid="instruction" />);

// The failure cases are expected; react-query would log each to the console.
setLogger({ log: () => {}, warn: () => {}, error: () => {} });

const mockedApi = useAuthenticatedApi as jest.MockedFunction<typeof useAuthenticatedApi>;

const PLAN = [
  { node: 'adset', action: 'update', params: {}, id: '1' },
  { node: 'adset', action: 'update', params: {}, id: '2' },
];

const run = (overrides: Partial<OptimizeRun>): OptimizeRun => ({
  id: 'run-1',
  status: 'Requested',
  attempts: 0,
  created_at: '2026-12-17T17:33:20Z',
  claimed_at: null,
  finished_at: null,
  age_seconds: 0,
  instructions: null,
  error: null,
  ...overrides,
});

const finished = run({
  status: 'Finished',
  attempts: 1,
  finished_at: '2026-12-17T17:34:47Z',
  age_seconds: 90,
  instructions: PLAN as any,
});

let api: {
  startOptimizeRun: jest.Mock;
  fetchOptimizeRun: jest.Mock;
  fetchLatestOptimizeRun: jest.Mock;
};

beforeEach(() => {
  api = {
    startOptimizeRun: jest.fn(),
    fetchOptimizeRun: jest.fn(),
    fetchLatestOptimizeRun: jest.fn().mockResolvedValue({ data: null }),
  };
  mockedApi.mockReturnValue(api as any);
});

const renderOptimize = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Optimize
        id="optimize"
        globalData={{} as any}
        study={{} as any}
        facebookAccount={{} as any}
      />
    </QueryClientProvider>
  );

const button = () => screen.getByRole('button');

describe('Optimize', () => {
  it('starts a run, shows progress while polling, then the plan', async () => {
    api.startOptimizeRun.mockResolvedValue({ data: run({}) });
    api.fetchOptimizeRun
      .mockResolvedValueOnce({
        data: run({ status: 'Processing', attempts: 1, age_seconds: 5 }),
      })
      .mockResolvedValue({ data: finished });
    renderOptimize();
    await waitFor(() => expect(button()).not.toBeDisabled());

    userEvent.click(button());

    expect(await screen.findByRole('status')).toHaveTextContent(/Optimizing|Queued/);
    expect(button()).toBeDisabled();

    await waitFor(() => expect(screen.getAllByTestId('instruction')).toHaveLength(2), {
      timeout: 5000,
    });
    expect(screen.queryByRole('status')).toBeNull();
    expect(button()).not.toBeDisabled();
    expect(api.fetchOptimizeRun).toHaveBeenCalledWith({
      studySlug: 'my-study',
      runId: 'run-1',
    });
  });

  it("resumes the study's active run after a reload", async () => {
    const processing = run({ status: 'Processing', attempts: 1, age_seconds: 75 });
    api.fetchLatestOptimizeRun.mockResolvedValue({ data: processing });
    api.fetchOptimizeRun.mockResolvedValue({ data: processing });
    renderOptimize();

    expect(await screen.findByRole('status')).toHaveTextContent('Running for 1m 15s');
    expect(api.startOptimizeRun).not.toHaveBeenCalled();
  });

  it('shows a recently finished plan after a reload, not an old one', async () => {
    api.fetchLatestOptimizeRun.mockResolvedValue({ data: finished });
    api.fetchOptimizeRun.mockResolvedValue({ data: finished });
    const { unmount } = renderOptimize();
    expect(await screen.findAllByTestId('instruction')).toHaveLength(2);
    unmount();

    const stale = { ...finished, age_seconds: RESUME_FINISHED_SECONDS + 1 };
    api.fetchLatestOptimizeRun.mockResolvedValue({ data: stale });
    api.fetchOptimizeRun.mockClear();
    renderOptimize();

    await waitFor(() => expect(button()).not.toBeDisabled());
    expect(screen.queryByTestId('instruction')).toBeNull();
    expect(api.fetchOptimizeRun).not.toHaveBeenCalled();
  });

  it("shows a failed run's own error", async () => {
    api.startOptimizeRun.mockResolvedValue({ data: run({}) });
    api.fetchOptimizeRun.mockResolvedValue({
      data: run({
        status: 'Failed',
        error: { status: 429, detail: 'Facebook is rate limiting this ad account' },
      }),
    });
    renderOptimize();
    await waitFor(() => expect(button()).not.toBeDisabled());

    userEvent.click(button());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Facebook is rate limiting this ad account'
    );
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('says the run may still be going when polling fails', async () => {
    api.startOptimizeRun.mockResolvedValue({ data: run({}) });
    api.fetchOptimizeRun.mockRejectedValue(
      new Error('Could not check on the Optimize run.')
    );
    renderOptimize();
    await waitFor(() => expect(button()).not.toBeDisabled());

    userEvent.click(button());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      /Could not check on the Optimize run\. The run may still be going/
    );
    expect(button()).not.toBeDisabled();
  });

  it('shows why a run could not be started', async () => {
    api.startOptimizeRun.mockRejectedValue(new Error('Study not found: my-study'));
    renderOptimize();
    await waitFor(() => expect(button()).not.toBeDisabled());

    userEvent.click(button());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Study not found: my-study'
    );
  });
});

describe('polling helpers', () => {
  it('backs off as the run gets older', () => {
    const delays = [0, 30, 120, 400].map(age => pollDelayMs(run({ age_seconds: age })));
    expect(delays).toEqual([2000, 3000, 5000, 10000]);
  });

  it('resumes active runs of any age and finished ones only while fresh', () => {
    expect(shouldResume(run({ age_seconds: 5000 }))).toBe(true);
    expect(shouldResume({ ...finished, age_seconds: 60 })).toBe(true);
    expect(shouldResume({ ...finished, age_seconds: RESUME_FINISHED_SECONDS + 1 })).toBe(
      false
    );
    expect(shouldResume(null)).toBe(false);
  });

  it('formats elapsed time', () => {
    expect(formatElapsed(42)).toBe('42s');
    expect(formatElapsed(75)).toBe('1m 15s');
  });
});
