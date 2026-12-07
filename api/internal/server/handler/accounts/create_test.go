package accounts_test

import (
	"context"
	"fmt"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/vlab-research/vlab/api/internal/testhelpers"
	"github.com/vlab-research/vlab/api/internal/types"
)

func TestHandler_Account_Create(t *testing.T) {
	assert := require.New(t)
	userId := testhelpers.CurrentUserID

	testcases := []struct {
		account        interface{}
		description    string
		expectedStatus int
		expectedRes    string
	}{
		{
			account: types.Account{
				UserID:   userId,
				Name:     "fly123",
				AuthType: "fly",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"api_key": "supersecret"
						}
					}
					`),
			},
			expectedStatus: 201,
			expectedRes:    `{"data":{"name":"fly123","authType":"fly"}}`,
			description:    "return 201 for a valid fly account, echoing no material back",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "typeform-test",
				AuthType: "typeform",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"key": "supersecret"
						}
					}
					`),
			},
			expectedStatus: 201,
			expectedRes:    `{"data":{"name":"typeform-test","authType":"typeform"}}`,
			description:    "return 201 for a valid typeform account",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "invalid-creds",
				AuthType: "fly",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"api_key": 5
						}
					}
					`),
			},
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"The submitted credentials are not valid for this account type","code":"invalid_request"}}`,
			description:    "return 400 when the credentials are not valid",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "",
				AuthType: "fly",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"api_key": "supersecret"
						}
					}
					`),
			},
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"The account is missing required fields","code":"invalid_request"}}`,
			description:    "return 400 when the name is missing",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "Invalid",
				AuthType: "Invalid",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"api_key": "supersecret"
						}
					}
					`),
			},
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"'Invalid' is not an accepted account type","code":"invalid_request"}}`,
			description:    "return 400 for an unknown account type",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "agent",
				AuthType: "api_key",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"token": "supersecret",
							"id": "42"
						}
					}
					`),
			},
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"'api_key' is not an accepted account type","code":"invalid_request"}}`,
			description:    "return 400 for the api_key authType",
		},
		{
			account: types.Account{
				UserID:   userId,
				Name:     "legacy-agent",
				AuthType: "api_token",
				Account: []byte(`
					{
						"createdAt": null,
						"credentials": {
							"token": "supersecret",
							"id": "42"
						}
					}
					`),
			},
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"'api_token' is not an accepted account type","code":"invalid_request"}}`,
			description:    "return 400 for the api_token authType",
		},
	}

	for _, tc := range testcases {
		t.Run(fmt.Sprintf("should %s", tc.description),
			func(t *testing.T) {
				testhelpers.DeleteAllStudies(t)
				testhelpers.DeleteAllUsers(t)
				testhelpers.DeleteAllAccounts(t)
				testhelpers.CreateUser(t)
				res := createAccountRequest(t, tc.account)
				assert.Contains(tc.expectedRes, res.Body)
				assert.Equal(tc.expectedStatus, res.StatusCode)
				assert.NotContains(res.Body, "supersecret")
			})
	}

}

func TestHandler_Account_Create_RejectsKeyRows(t *testing.T) {
	assert := require.New(t)

	testhelpers.DeleteAllStudies(t)
	testhelpers.DeleteAllUsers(t)
	testhelpers.DeleteAllAccounts(t)
	testhelpers.CreateUser(t)

	for _, authType := range []string{"api_key", "api_token", "api_token_revoked"} {
		res := createAccountRequest(t, types.Account{
			Name:     fmt.Sprintf("rejected-%s", authType),
			AuthType: types.AccountType(authType),
			Account:  []byte(`{"createdAt": null, "credentials": {"token": "supersecret", "id": "42"}}`),
		})
		assert.Equal(400, res.StatusCode)
	}

	r := testhelpers.GetRepositories()
	var count int
	err := r.Db.QueryRow(
		"SELECT count(*) FROM credentials WHERE user_id = $1 AND entity IN ('api_key', 'api_token', 'api_token_revoked')",
		testhelpers.CurrentUserID,
	).Scan(&count)
	assert.NoError(err)
	assert.Equal(0, count)
}

func createAccountRequest(t *testing.T, a interface{}) testhelpers.Response {
	t.Helper()
	r := testhelpers.GetRepositories()
	r.User.Create(context.TODO(), testhelpers.CurrentUserID)
	return testhelpers.PerformPostRequest(
		"/accounts",
		testhelpers.CurrentUserID,
		r,
		a,
	)
}
