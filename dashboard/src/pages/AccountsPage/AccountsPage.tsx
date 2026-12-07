import React, { useState, useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import ErrorPlaceholder from '../../components/ErrorPlaceholder';
import PageLayout from '../../components/PageLayout';
import CreateAccountModal from './components/modal/CreateAccountModal';
import CreateApiKeyModal from './components/modal/CreateApiKeyModal';
import RevealApiKeyModal from './components/modal/RevealApiKeyModal';
import NewAccountButton from './components/accounts/NewAccountButton';
import ApiKeysCard from './components/keys/ApiKeysCard';
import AccountList, {
  AccountListSkeleton,
} from './components/accounts/AccountList';
import { Notyf } from 'notyf';
import useAccounts from './hooks/useAccounts';
import useApiKeys from './hooks/useApiKeys';
import useCreateAccount from './hooks/useCreateAccount';
import useCreateFacebookAccount from './hooks/useCreateFacebookAccount';
import useDeleteAccount from './hooks/useDeleteAccount';
import { Account, ApiKeyInfo } from '../../types/account';
import useAuthenticatedApi from '../../hooks/useAuthenticatedApi';


const notifyError = (message: string) => {
  new Notyf().error({
    message: `${message}`,
    background: 'rgb(251 113 133)',
    dismissible: true,
  });
};


const AcccountsPage: React.FC<any> = () => {
  const [open, setOpen] = useState(false);

  return (
    <PageLayout title={'Access'}>
      <PageContent open={open} setOpen={setOpen} />
    </PageLayout>
  );
};

type PageContentProps = {
  open: boolean;
  setOpen: React.Dispatch<React.SetStateAction<boolean>>;
};

const PageContent: React.FC<PageContentProps> = ({ open, setOpen }) => {
  const { search } = useLocation();
  // The freshly minted or rotated secret. Shown exactly once, in the reveal
  // modal, and never stored anywhere by the dashboard.
  const [mintedKey, setMintedKey] = useState<string | null>(null);
  const [createKeyOpen, setCreateKeyOpen] = useState(false);

  const { query, queryKey, queryClient, accounts, errorMessage } = useAccounts();
  const {
    query: keysQuery,
    queryKey: keysQueryKey,
    queryClient: keysQueryClient,
    keys,
    errorMessage: keysErrorMessage,
  } = useApiKeys();

  const { generateApiKey, rotateApiKey, revokeApiKey } = useAuthenticatedApi();

  const onSettled = () => {
    queryClient.invalidateQueries({ queryKey: [queryKey] })
    setOpen(false)
  }

  const { isCreating, createAccount } = useCreateAccount(onSettled);
  const { isDeleting, deleteAccount } = useDeleteAccount(onSettled);
  const { isCreating: facebookCreating, createFacebookAccount } = useCreateFacebookAccount(onSettled);

  const invalidateKeys = () => {
    keysQueryClient.invalidateQueries({ queryKey: [keysQueryKey] });
  };

  useEffect(() => {
    const values = new URLSearchParams(search.substring(search.indexOf('?')));
    if (values.get('type') === 'facebook' && values.get('code')) {
      createFacebookAccount({ code: values.get('code') });
    }
  }, [createFacebookAccount, search]);

  const facebookHandler = () => {
    const clientID = process.env.REACT_APP_FACEBOOK_CLIENT_ID;
    const configId = process.env.REACT_APP_FACEBOOK_CONFIGURATION_ID;
    const redirect = `${window.location.href}?type=facebook`;
    const fb = `https://www.facebook.com/v16.0/dialog/oauth`;
    const params = `client_id=${clientID}&config_id=${configId}&redirect_uri=${redirect}&response_type=code`;
    window.location.replace(`${fb}?${params}`);
  };

  const createOrUpdateAccount = async (account: Account) => {

    if (account.authType === 'facebook') {
      return facebookHandler()
    }

    const validatedCredentials = JSON.parse(
      JSON.stringify(account?.connectedAccount?.credentials),
      (_, value) => value ?? value
    );

    createAccount({
      name: account.name,
      authType: account.authType,
      connectedAccount: {
        createdAt: Date.now(),
        credentials: validatedCredentials,
      },
    });
  };

  const handleCreateKey = async (name: string, scopes: string[]) => {
    try {
      const res = await generateApiKey({ name, scopes });
      setMintedKey(res.data.token);
    } catch (error: any) {
      notifyError(error.message);
    }
  };

  const handleRotateKey = async (key: ApiKeyInfo) => {
    try {
      const res = await rotateApiKey({ id: key.id });
      invalidateKeys();
      setMintedKey(res.data.token);
    } catch (error: any) {
      notifyError(error.message);
    }
  };

  const handleRevokeKey = async (key: ApiKeyInfo) => {
    const confirmed = window.confirm(
      `Revoke the API key "${key.name}"? It stops working within 30 seconds. ` +
        'This cannot be undone.'
    );
    if (!confirmed) return;

    try {
      await revokeApiKey({ id: key.id });
      invalidateKeys();
    } catch (error: any) {
      notifyError(error.message);
    }
  };

  const isLoading =
    query.isLoading ||
    keysQuery.isLoading ||
    isCreating ||
    isDeleting ||
    facebookCreating;

  if (query.isError) {
    return (
      <ErrorPlaceholder
        onClickTryAgain={query.refetch}
        message={errorMessage}
      />
    );
  }

  return (
    <>
      <ApiKeysCard
        keys={keys}
        isLoading={keysQuery.isLoading}
        isError={keysQuery.isError}
        errorMessage={keysErrorMessage}
        onRefetch={keysQuery.refetch}
        onCreate={() => setCreateKeyOpen(true)}
        onRotate={handleRotateKey}
        onRevoke={handleRevokeKey}
      />

      <section className="mb-8" data-testid="connected-services-card">
        <div className="flex items-center justify-between mb-3">
          <div>
            <h2 className="text-lg font-medium text-gray-900">
              Connected services
            </h2>
            <p className="text-sm text-gray-500">
              Credentials vlab uses to reach your survey and advertising
              accounts.
            </p>
          </div>
          <NewAccountButton
            open={open}
            setOpen={setOpen}
            testId="new-account-button"
          />
        </div>

        {isLoading ? (
          <AccountListSkeleton number={accounts.length} />
        ) : (
          <AccountList
            accounts={accounts}
            deleteAccount={deleteAccount}
            updateAccount={createOrUpdateAccount}
          ></AccountList>
        )}
      </section>

      <CreateAccountModal
        open={open}
        setOpen={setOpen}
        handleModal={createOrUpdateAccount}
      />
      <CreateApiKeyModal
        open={createKeyOpen}
        setOpen={setCreateKeyOpen}
        onCreate={handleCreateKey}
      />
      <RevealApiKeyModal
        token={mintedKey}
        onClose={() => {
          setMintedKey(null);
          invalidateKeys();
        }}
      />
    </>
  );
};

export default AcccountsPage;
