import { useInfiniteQuery } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';

const limit = 100;
const defaultErrorMessage =
  'Something went wrong while fetching your campaigns';

const useCampaigns = (accountNumber: string | undefined, credentialsKey: string | undefined) => {
  const { fetchCampaigns } = useAuthenticatedApi();
  const queryKey = `campaigns${accountNumber}${credentialsKey}`;

  const account = accountNumber!

  const query = useInfiniteQuery(
    queryKey,
    ({ pageParam: cursor }) =>
      fetchCampaigns({
        limit,
        accountNumber: account,
        cursor,
        credentialsKey,
        defaultErrorMessage,
      }),
    {
      getNextPageParam: lastPage => lastPage.paging.after,
      enabled: accountNumber !== undefined,
    }
  );

  return {
    query,
    campaigns: (query.data?.pages || []).flatMap(page => page.data),
    errorMessage: query.error || defaultErrorMessage,
  };
};

export default useCampaigns;
