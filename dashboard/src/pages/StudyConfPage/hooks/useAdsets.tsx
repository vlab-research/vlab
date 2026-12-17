import { useInfiniteQuery } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';

const limit = 100;

export const adsetsQueryKey = (
  campaign: string | undefined,
  credentialsKey: string | undefined
) => `adsets${campaign}${credentialsKey}`;

const useAdsets = (
  campaign: string | undefined,
  credentialsKey: string | undefined,
) => {

  const { fetchAdsets } = useAuthenticatedApi();
  const queryKey = adsetsQueryKey(campaign, credentialsKey);

  const defaultErrorMessage =
    'Something went wrong while fetching the adsets for this campaign';

  const definiteCampaign = campaign!;

  const query = useInfiniteQuery(
    queryKey,
    ({ pageParam: cursor }) =>
      fetchAdsets({
        limit,
        campaign: definiteCampaign,
        cursor,
        credentialsKey,
        defaultErrorMessage,
      }),
    {
      getNextPageParam: lastPage => lastPage.paging.after,
      enabled: campaign !== undefined,
    }
  );

  return {
    query,
    adsets: (query.data?.pages || []).flatMap(page => page.data),
    errorMessage: query.error || defaultErrorMessage,
  };
};

export default useAdsets;
