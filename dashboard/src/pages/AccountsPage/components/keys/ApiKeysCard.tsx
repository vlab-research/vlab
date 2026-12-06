import React, { useState } from 'react';
import PrimaryButton from '../../../../components/PrimaryButton';
import { ApiKeyInfo } from '../../../../types/account';

type ApiKeysCardProps = {
  keys: ApiKeyInfo[];
  isLoading: boolean;
  isError: boolean;
  errorMessage: string;
  onRefetch: () => void;
  onCreate: () => void;
  onRotate: (key: ApiKeyInfo) => void;
  onRevoke: (key: ApiKeyInfo) => void;
};

const DAY_MS = 24 * 60 * 60 * 1000;

const isFullAccess = (key: ApiKeyInfo) => key.scopes.includes('*');

const daysUntil = (iso: string | null): number | null => {
  if (!iso) return null;
  return Math.round((new Date(iso).getTime() - Date.now()) / DAY_MS);
};

const daysSince = (iso: string | null): number | null => {
  if (!iso) return null;
  return Math.round((Date.now() - new Date(iso).getTime()) / DAY_MS);
};

const formatDate = (iso: string | null): string =>
  iso ? new Date(iso).toLocaleDateString() : '—';

const formatExpiry = (key: ApiKeyInfo): string => {
  const left = daysUntil(key.expires_at);
  if (key.revoked && key.revoked_at) return `revoked ${formatDate(key.revoked_at)}`;
  if (key.expired || (left !== null && left < 0)) return 'expired';
  if (left === null) return '—';
  return `in ${left} d`;
};

const formatLastUsed = (key: ApiKeyInfo): string => {
  if (key.revoked) return '—';
  const ago = daysSince(key.last_used_at);
  if (ago === null) return 'never';
  if (ago === 0) return 'today';
  return `${ago} d ago`;
};

// Problems first: full access, then nearly expired, then long-unused, then the
// rest by newest. Revoked keys sink below everything regardless.
const problemRank = (key: ApiKeyInfo): number => {
  if (key.revoked) return 3;
  if (isFullAccess(key)) return 0;
  const left = daysUntil(key.expires_at);
  if (left !== null && left < 14) return 0;
  const used = daysSince(key.last_used_at);
  if (used !== null && used > 30) return 0;
  if (used === null) return 0; // never used yet
  return 1;
};

const sortedKeys = (keys: ApiKeyInfo[]): ApiKeyInfo[] =>
  [...keys].sort((a, b) => {
    const rank = problemRank(a) - problemRank(b);
    if (rank !== 0) return rank;
    return (
      new Date(b.created || 0).getTime() - new Date(a.created || 0).getTime()
    );
  });

const ApiKeysCard: React.FC<ApiKeysCardProps> = ({
  keys,
  isLoading,
  isError,
  errorMessage,
  onRefetch,
  onCreate,
  onRotate,
  onRevoke,
}) => {
  const [showRevoked, setShowRevoked] = useState(false);

  const revokedCount = keys.filter(k => k.revoked).length;
  const visible = sortedKeys(showRevoked ? keys : keys.filter(k => !k.revoked));

  return (
    <section className="mb-8" data-testid="api-keys-card">
      <div className="flex items-center justify-between mb-3">
        <div>
          <h2 className="text-lg font-medium text-gray-900">API keys</h2>
          <p className="text-sm text-gray-500">
            Tokens that grant access to vlab. Every key works for 365 days.
          </p>
        </div>
        <div className="flex items-center gap-3">
          {revokedCount > 0 && (
            <button
              type="button"
              data-testid="toggle-revoked-keys"
              onClick={() => setShowRevoked(!showRevoked)}
              className="text-sm text-gray-500 hover:text-gray-800 underline"
            >
              {showRevoked ? 'Hide revoked' : `Show revoked (${revokedCount})`}
            </button>
          )}
          <PrimaryButton testId="new-api-key-button" onClick={onCreate} size="200">
            New API key
          </PrimaryButton>
        </div>
      </div>

      {isLoading ? (
        <div
          className="bg-white shadow overflow-hidden sm:rounded-md divide-y divide-gray-200"
          data-testid="api-keys-skeleton"
        >
          <div className="px-4 py-4 animate-pulse">
            <div className="h-5 bg-gray-200 rounded w-2/5" />
          </div>
        </div>
      ) : isError ? (
        <div className="bg-white shadow overflow-hidden sm:rounded-md p-6 text-center">
          <p className="text-sm text-gray-700">{errorMessage}</p>
          <button
            type="button"
            onClick={onRefetch}
            className="mt-3 text-sm font-medium text-indigo-600 hover:text-indigo-500"
          >
            Try again
          </button>
        </div>
      ) : visible.length === 0 ? (
        <div className="bg-white shadow overflow-hidden sm:rounded-md">
          <div className="flex items-center justify-center h-32">
            <p className="text-sm text-gray-700">
              No API keys yet. Mint one to give a program access to vlab.
            </p>
          </div>
        </div>
      ) : (
        <div className="bg-white shadow overflow-hidden sm:rounded-md">
          <table className="min-w-full divide-y divide-gray-200 text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wider text-gray-500">
              <tr>
                <th className="px-4 py-3 font-medium">Name</th>
                <th className="px-4 py-3 font-medium">Key</th>
                <th className="px-4 py-3 font-medium">Scopes</th>
                <th className="px-4 py-3 font-medium">Created</th>
                <th className="px-4 py-3 font-medium">Last used</th>
                <th className="px-4 py-3 font-medium">Expires</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-200" data-testid="api-key-rows">
              {visible.map(key => (
                <tr
                  key={key.id}
                  className={key.revoked ? 'text-gray-400' : 'text-gray-900'}
                  data-testid="api-key-row"
                >
                  <td className="px-4 py-3 font-medium">{key.name}</td>
                  <td className="px-4 py-3">
                    <code className="font-mono text-xs">
                      vlab_{key.id}…
                    </code>
                  </td>
                  <td className="px-4 py-3">
                    {isFullAccess(key) ? (
                      <span
                        data-testid="full-access-badge"
                        className="inline-flex items-center rounded-md bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800"
                      >
                        * (full access)
                      </span>
                    ) : (
                      <span className="text-xs">{key.scopes.join(', ')}</span>
                    )}
                  </td>
                  <td className="px-4 py-3">{formatDate(key.created)}</td>
                  <td className="px-4 py-3">{formatLastUsed(key)}</td>
                  <td className="px-4 py-3">{formatExpiry(key)}</td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {!key.revoked && (
                      <>
                        <button
                          type="button"
                          data-testid="rotate-api-key"
                          onClick={() => onRotate(key)}
                          className="text-sm font-medium text-indigo-600 hover:text-indigo-500 mr-4"
                        >
                          Rotate
                        </button>
                        <button
                          type="button"
                          data-testid="revoke-api-key"
                          onClick={() => onRevoke(key)}
                          className="text-sm font-medium text-red-600 hover:text-red-500"
                        >
                          Revoke
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};

export default ApiKeysCard;
