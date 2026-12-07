package accounts_test

import (
	"context"
	"fmt"
	"net/url"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"github.com/vlab-research/vlab/api/internal/storage"
	"github.com/vlab-research/vlab/api/internal/testhelpers"
	"github.com/vlab-research/vlab/api/internal/types"
	sourcetypes "github.com/vlab-research/vlab/inference/sources/types"
)

func TestHandler_Account_List(t *testing.T) {
	assert := require.New(t)
	created := time.Date(2020, time.November, 10, 23, 0, 0, 0, time.UTC)
	testcases := []struct {
		accounts       []types.Account
		description    string
		expectedStatus int
		expectedRes    []string
		unexpectedRes  []string
		params         map[string]string
	}{
		{
			accounts: []types.Account{
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "fly123",
					AuthType: "fly",
					ConnectedAccount: types.FlyConnectedAccount{
						Credentials: sourcetypes.FlyCredentials{
							APIKey: "supersecret",
						},
					},
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "typeform-test",
					AuthType: "typeform",
					ConnectedAccount: types.TypeformConnectedAccount{
						Credentials: sourcetypes.TypeformCredentials{
							Key: "supersecret",
						},
					},
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "alchemer*!",
					AuthType: "alchemer",
					ConnectedAccount: types.AlchemerConnectedAccount{
						Credentials: sourcetypes.AlchemerCreds{
							ApiToken:       "supersecret",
							ApiTokenSecret: "supersecret",
						},
					},
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "qualtrics-test",
					AuthType: "qualtrics",
					ConnectedAccount: types.QualtricsConnectedAccount{
						Credentials: sourcetypes.QualtricsCredentials{
							APIKey: "supersecret",
						},
					},
				},
			},
			expectedStatus: 200,
			expectedRes: []string{
				`"name":"fly123"`, `"authType":"typeform"`, `"connectedAccount":{"createdAt":"`,
			},
			unexpectedRes: []string{
				`supersecret`, `credentials`, `"userId"`,
			},
			description: "return 200 with a list of accounts, carrying no secret material",
		},
		{
			accounts:       []types.Account{},
			expectedStatus: 200,
			expectedRes:    []string{`"data":[]`},
			description:    "return 200 with no data",
		},
		{
			accounts: []types.Account{
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "typeform-test",
					AuthType: "typeform",
					ConnectedAccount: types.TypeformConnectedAccount{
						Credentials: sourcetypes.TypeformCredentials{
							Key: "supersecret",
						},
					},
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "alchemer*!",
					AuthType: "alchemer",
					ConnectedAccount: types.AlchemerConnectedAccount{
						Credentials: sourcetypes.AlchemerCreds{
							ApiToken:       "supersecret",
							ApiTokenSecret: "supersecret",
						},
					},
				},
			},
			expectedStatus: 200,
			expectedRes:    []string{`"name":"alchemer*!"`},
			unexpectedRes:  []string{`typeform-test`},
			params:         map[string]string{"type": "alchemer"},
			description:    "return 200 with a filtered list",
		},
		{
			accounts: []types.Account{
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "agent",
					AuthType: "api_token",
					ConnectedAccount: types.VlabApiKeyConnectedAccount{
						Credentials: types.VlabApiKeyCreds{
							Token: "supersecret",
							ID:    "42",
						},
					},
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "dead-agent",
					AuthType: "api_token_revoked",
				},
				{
					UserID:   testhelpers.CurrentUserID,
					Name:     "dashboard-copy",
					AuthType: "api_key",
					ConnectedAccount: types.VlabApiKeyConnectedAccount{
						Credentials: types.VlabApiKeyCreds{
							Token: "supersecret",
							ID:    "42",
						},
					},
				},
			},
			expectedStatus: 200,
			expectedRes:    []string{`"data":[]`},
			unexpectedRes:  []string{`api_token`, `api_key`, `supersecret`},
			description:    "hide API-key rows; keys are the adopt service's domain",
		},
	}

	for _, tc := range testcases {
		t.Run(fmt.Sprintf("should %s", tc.description),
			func(t *testing.T) {
				testhelpers.DeleteAllStudies(t)
				testhelpers.DeleteAllUsers(t)
				testhelpers.DeleteAllAccounts(t)
				testhelpers.CreateUser(t)
				for _, a := range tc.accounts {
					err := testhelpers.CreateAccounts(t, a, created)
					assert.NoError(err)
				}
				res := listAccountRequest(tc.params)
				for _, expected := range tc.expectedRes {
					assert.Contains(res.Body, expected)
				}
				for _, unexpected := range tc.unexpectedRes {
					assert.NotContains(res.Body, unexpected)
				}
				assert.Equal(res.StatusCode, tc.expectedStatus)
			})
	}

}

func listAccountRequest(params map[string]string) testhelpers.Response {
	r := testhelpers.GetRepositories()
	r.User.Create(context.TODO(), testhelpers.CurrentUserID)
	return testhelpers.PerformGetRequest(
		fmt.Sprintf("/accounts?%s", generateURLString(params)),
		storage.Repositories{
			Account: testhelpers.GetRepositories().Account,
		},
	)
}

func generateURLString(p map[string]string) string {
	values := url.Values{}
	for k, v := range p {
		values.Add(k, v)
	}

	return values.Encode()
}
