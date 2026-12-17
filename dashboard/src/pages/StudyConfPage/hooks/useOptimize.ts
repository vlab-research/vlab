import { useMutation } from 'react-query';
import { Notyf } from 'notyf';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';
import { useQueryClient } from 'react-query';
import { queryKey } from './useStudyConf';
import { OptimizeStudyApiResponse } from '../../../types/study';

const useOptimize = (

) => {
  const notyf = new Notyf();
  const queryClient = useQueryClient()

  const { optimizeStudy } = useAuthenticatedApi();

  const { mutate: optimizeMutation, isLoading, isError, data, error } = useMutation<
    OptimizeStudyApiResponse,
    Error,
    { studySlug: string }
  >(
    ({ studySlug }: { studySlug: string }) =>

      optimizeStudy({ studySlug }),
    {

      onMutate: async () => {
        // or push to globalData here for optimistic updating
      },
      onSuccess: () => {
        queryClient.invalidateQueries(queryKey)

        notyf.success({
          message: "optimized?",
          background: 'rgb(67 56 202)',
        });
      },
      onError: (error) => {
        queryClient.invalidateQueries([queryKey])

        // undo optimistic update...
        notyf.error({
          message: `${error.message}`,
          dismissible: true,
        });
      },
      onSettled: () => {

      },
    }
  );

  return {
    optimize: optimizeMutation,
    data: data,
    isLoading: isLoading || !!queryClient.isFetching(),
    isRunning: isLoading,
    error,
    errorOnCreateStudyConf: isError,
  };
};

export default useOptimize;
