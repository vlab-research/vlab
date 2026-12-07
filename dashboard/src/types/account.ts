import { ApiResponse } from './api';

export interface AccountsApiResponse extends ApiResponse<Account[]> {}
export interface AccountApiResponse extends ApiResponse<Account> {}

export interface CreateAccountApiResponse extends ApiResponse<Account> {}

export interface CreateFacebookAccount {
  code: string;
}

export interface Account {
  id?: string;
  name: string;
  authType: string;
  connectedAccount?: ConnectedAccount;
}

export interface ConnectedAccount {
  createdAt: number;
  credentials?: object;
}

export interface TypeformAccount extends ConnectedAccount {
  credentials: {
    key: string;
  };
}

export interface FlyAccount extends ConnectedAccount {
  credentials: {
    api_key: string;
  };
}

export interface AlchemerAccount extends ConnectedAccount {
  credentials: {
    api_token: string;
    api_token_secret: string;
  };
}

export interface QualtricsAccount extends ConnectedAccount {
  credentials: {
    api_key: string;
  };
}

export interface FacebookAccount extends ConnectedAccount {
  credentials: {
    token: string;
  };
}

// The accounts API never returns stored secrets, so edit forms render their
// fields from this list instead of from anything in the response.
export const ACCOUNT_CREDENTIAL_FIELDS: Record<string, string[]> = {
  typeform: ['key'],
  fly: ['api_key'],
  alchemer: ['api_token', 'api_token_secret'],
  qualtrics: ['api_key'],
  facebook: [], // connected through the OAuth redirect, not a form
};

// A researcher API key, as listing it returns it: only public facts. The
// secret exists once, in the mint/rotate response, and is never here.
export interface ApiKeyInfo {
  id: string; // public id, same handle the rotate/revoke routes address
  name: string;
  scopes: string[]; // full access is an explicit '*', never implied
  created: string | null;
  expires_at: string | null; // fixed at mint + 365 days
  expired: boolean;
  revoked: boolean;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface ApiKeysApiResponse extends ApiResponse<{ keys: ApiKeyInfo[] }> {}
