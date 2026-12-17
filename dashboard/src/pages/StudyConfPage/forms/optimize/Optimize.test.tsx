import React from 'react';
import { render, screen } from '@testing-library/react';
import Optimize from './Optimize';
import useOptimize from '../../hooks/useOptimize';

jest.mock('react-router-dom', () => ({
  useParams: () => ({ studySlug: 'my-study' }),
}));
jest.mock('../../hooks/useOptimize');
jest.mock('./Instruction', () => () => <div data-testid="instruction" />);

const mockedUseOptimize = useOptimize as jest.MockedFunction<typeof useOptimize>;

const hookState = (overrides: Partial<ReturnType<typeof useOptimize>>) =>
  ({
    optimize: jest.fn(),
    data: undefined,
    isLoading: false,
    isRunning: false,
    error: null,
    errorOnCreateStudyConf: false,
    ...overrides,
  } as ReturnType<typeof useOptimize>);

const renderOptimize = () =>
  render(
    <Optimize
      id="optimize"
      globalData={{} as any}
      study={{} as any}
      facebookAccount={{} as any}
    />
  );

describe('Optimize', () => {
  it('says a run is in progress and how long it takes', () => {
    mockedUseOptimize.mockReturnValue(hookState({ isLoading: true, isRunning: true }));
    renderOptimize();

    expect(screen.getByRole('status')).toHaveTextContent(/Optimizing/);
    expect(screen.getByRole('status')).toHaveTextContent(/minutes/);
    expect(screen.getByRole('button')).toBeDisabled();
  });

  it('shows the error inline once the run has failed', () => {
    mockedUseOptimize.mockReturnValue(
      hookState({ error: new Error('The run may still be completing on the server.') })
    );
    renderOptimize();

    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent(/may still be completing/);
  });

  it('lists the planned instructions', () => {
    mockedUseOptimize.mockReturnValue(
      hookState({
        data: {
          data: [
            { node: 'adset', action: 'update', params: {}, id: '1' },
            { node: 'adset', action: 'update', params: {}, id: '2' },
          ],
        } as any,
      })
    );
    renderOptimize();

    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getAllByTestId('instruction')).toHaveLength(2);
  });
});
