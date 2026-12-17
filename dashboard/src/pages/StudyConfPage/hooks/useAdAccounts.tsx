import { useInfiniteQuery } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';

const limit = 100;
const defaultErrorMessage =
  'Something went wrong while fetching your ad accounts.';

const useAdAccounts = (credentialsKey: string | undefined) => {
  const { fetchAdAccounts } = useAuthenticatedApi();
  const queryKey = `adAccounts${credentialsKey}`;

  const query = useInfiniteQuery(
    queryKey,
    ({ pageParam: cursor }) =>
      fetchAdAccounts({
        limit,
        cursor,
        credentialsKey,
        defaultErrorMessage,
      }),
    {
      getNextPageParam: lastPage => lastPage.paging.after,
    }
  );

  return {
    query,
    adAccounts: (query.data?.pages || []).flatMap(page => page.data),
    errorMessage: query.error || defaultErrorMessage,
  };
};

export default useAdAccounts;
