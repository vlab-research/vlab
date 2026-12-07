import { useQuery, useQueryClient } from 'react-query';
import useAuthenticatedApi from '../../../hooks/useAuthenticatedApi';
import { type ApiKeyInfo } from '../../../types/account';

const defaultErrorMessage =
  'Something went wrong while fetching your API keys.';

const queryKey = 'apiKeys';

// Revoked keys come along in the same fetch and are hidden client-side: the
// card's toggle is a pure display concern and does not need a second request.
const useApiKeys = () => {
  const { fetchApiKeys } = useAuthenticatedApi();
  const queryClient = useQueryClient();

  const query = useQuery<ApiKeyInfo[], string>(queryKey, () =>
    fetchApiKeys({
      includeRevoked: true,
      defaultErrorMessage,
    })
  );

  return {
    query,
    queryKey,
    queryClient,
    keys: query.data || [],
    errorMessage: defaultErrorMessage,
  };
};

export default useApiKeys;
