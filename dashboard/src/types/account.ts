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
  api_key: [], // minted by the adopt service; never stored as an account
};
