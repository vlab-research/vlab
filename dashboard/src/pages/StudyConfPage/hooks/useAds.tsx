import { useInfiniteQuery } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';

const limit = 100;

const useAds = (
  campaign: string | undefined,
  credentialsKey: string | undefined,
) => {

  const { fetchAds } = useAuthenticatedApi();
  const queryKey = `ads${campaign}${credentialsKey}`;

  const defaultErrorMessage =
    'Something went wrong while fetching the ads for this campaign';

  const definiteCampaign = campaign!;

  const query = useInfiniteQuery(
    queryKey,
    ({ pageParam: cursor }) =>
      fetchAds({
        limit,
        campaign: definiteCampaign,
        cursor,
        credentialsKey,
        defaultErrorMessage,
      }),
    {
      getNextPageParam: lastPage => lastPage?.paging?.after,
      enabled: campaign !== undefined,
    }
  );

  return {
    query,
    ads: (query.data?.pages || []).flatMap(page => page.data),
    errorMessage: query.error || defaultErrorMessage,
  };
};

export default useAds;
