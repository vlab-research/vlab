import React from 'react';
import { useParams } from 'react-router-dom';
import PrimaryButton from '../../../../components/PrimaryButton';
import { GlobalFormData, CreateStudy as StudyType } from '../../../../types/conf';
import ConfWrapper from '../../components/ConfWrapper';
import { Account } from '../../../../types/account';
import { OptimizeRun } from '../../../../types/study';
import useOptimizeRun from '../../hooks/useOptimizeRun';
import Instruction from './Instruction';

interface Props {
  id: string;
  globalData: GlobalFormData;
  study: StudyType;
  facebookAccount: Account;
}

export const formatElapsed = (seconds: number): string => {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
};

const progressMessage = (run: OptimizeRun | null): string => {
  if (!run || run.status === 'Requested') {
    return 'Queued: waiting for a worker to start computing the plan.';
  }
  return (
    'Optimizing: reading your campaigns from Facebook and rebuilding this ' +
    "study's reports. This usually takes one to three minutes; you can leave " +
    `this page and come back. Running for ${formatElapsed(run.age_seconds)}.`
  );
};

const Optimize: React.FC<Props> = () => {
  const params = useParams<{ studySlug: string }>();
  const studySlug = params.studySlug;

  const { start, run, isActive, isLoadingLatest, instructions, error } =
    useOptimizeRun(studySlug);

  return (
    <ConfWrapper>
      <PrimaryButton onClick={start} loading={isActive || isLoadingLatest}>
        Optimize
      </PrimaryButton>

      {isActive ? (
        <p role="status" className="py-6 text-sm/6 text-gray-900">
          {progressMessage(run)}
        </p>
      ) : null}

      {!isActive && error ? (
        <p role="alert" className="py-6 text-sm/6 text-red-700">
          {error}
        </p>
      ) : null}

      {instructions ? (
        <p className="py-6 text-sm/6 text-gray-900">
          {instructions.length
            ? 'Given the current state of your campaigns on Facebook, please run the following instructions in order to optimize this study:'
            : 'There is nothing to change on Facebook right now.'}
          {run?.finished_at
            ? ` (Planned at ${new Date(run.finished_at).toLocaleTimeString()}.)`
            : null}
        </p>
      ) : null}

      {instructions?.map((instruction, i) => (
        <Instruction instruction={instruction} key={i} studySlug={studySlug} />
      ))}
    </ConfWrapper>
  );
};

export default Optimize;
