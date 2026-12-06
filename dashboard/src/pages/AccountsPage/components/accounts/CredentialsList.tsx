import React, { useEffect, useState } from 'react';
import PrimaryButton from '../../../../components/PrimaryButton';
import DeleteButton from '../../../../components/DeleteButton';
import { InfoBanner } from '../../../../components/InfoBanner';
import Credential from './Credential';
import { Account, ACCOUNT_CREDENTIAL_FIELDS } from '../../../../types/account';

type Props = {
  account: Account;
  index: number;
  updateAccount: (account: Account) => void;
  deleteAccount: (account: Account) => void;
};

const CredentialsList: React.FC<Props> = ({
  account,
  index,
  updateAccount,
  deleteAccount,
}) => {
  // Stored secrets are never returned by the API, so the edit form starts
  // empty every time; updating means re-entering the secret.
  const fields = ACCOUNT_CREDENTIAL_FIELDS[account.authType] ?? [];
  const [credentials, setCredentials] = useState<Record<string, string>>({});

  useEffect(() => {
    setCredentials({});
  }, [account.name]);

  const handleSubmitForm = (e: any): void => {
    e.preventDefault();
    updateAccount({
      ...account,
      connectedAccount: {
        createdAt: account.connectedAccount?.createdAt || 0,
        credentials,
      },
    });
  };

  const handleChange = (e: any): void => {
    setCredentials({
      ...credentials,
      [e.target.name]: e.target.value,
    });
  };

  const handleDelete = () => {
    deleteAccount(account);
  };

  const isConnected = account.connectedAccount?.createdAt !== 0;

  return (
    <form onSubmit={handleSubmitForm} className="col-span-3">
      <NameInput name={account.name} index={index} error={undefined} />
      {isConnected && fields.length > 0 && (
        <InfoBanner message="For security, the stored secret is never shown. To update this account, re-enter its secret below." />
      )}
      {account.authType !== 'facebook' &&
        fields.map(key => (
          <Credential
            key={`${key}-${index}`}
            index={index}
            name={key}
            show={true}
            value={credentials[key] ?? ''}
            authType={account.authType}
            error={undefined}
            handleChange={handleChange}
            isDirty={true}
          />
        ))}
      {account.authType === 'facebook' && (
        <InfoBanner message="Please note this will not be functional until Facebook approves the Virtual Lab application" />
      )}
      <div className="flex items-center py-3 justify-end">
        <div className="mr-1.5">
          <DeleteButton onClick={handleDelete} />
        </div>
        <PrimaryButton
          type="submit"
          testId={`existing-account-submit-button-${index}`}
          loading={false}
          leftIcon={isConnected ? 'RefreshIcon' : 'LinkIcon'}
        >
          {isConnected ? 'Update' : 'Connect'}
        </PrimaryButton>
      </div>
    </form>
  );
};

type NameInputProps = {
  name: string;
  index: number;
  error: string | undefined;
};

const NameInput: React.FC<NameInputProps> = ({ name, index, error }) => {
  return (
    <div className="flex flex-col mb-4">
      <label className="block mb-2 text-sm font-medium text-gray-900 dark:text-gray-300">
        Name
      </label>
      <input
        id={`${name}-${index}`}
        name={name}
        type="text"
        className={
          'block w-full shadow-sm sm:text-sm rounded-md text-gray-700 opacity-50 cursor-not-allowed ' +
          ((error ?? '').trim() !== ''
            ? 'focus:ring-red-500 focus:border-red-500 border-red-300 text-red-900 pr-10'
            : 'focus:ring-indigo-500 focus:border-indigo-500 border-gray-300')
        }
        placeholder={name}
        data-testid={`account-name-input-${index}`}
        value={name}
        disabled
      />
    </div>
  );
};

export default CredentialsList;
