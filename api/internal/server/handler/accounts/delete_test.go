package accounts_test

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"github.com/vlab-research/vlab/api/internal/testhelpers"
	"github.com/vlab-research/vlab/api/internal/types"
)

func TestHandler_Account_Delete(t *testing.T) {
	assert := require.New(t)
	authType := types.AccountType("fly")
	created := time.Date(2020, time.November, 10, 23, 0, 0, 0, time.UTC)
	testcases := []struct {
		account        types.Account
		blockingStudy  bool
		userID         string
		description    string
		expectedStatus int
		expectedRes    string
	}{
		{
			account: types.Account{
				UserID:   testhelpers.CurrentUserID,
				Name:     "fly123",
				AuthType: authType,
			},
			userID:         testhelpers.CurrentUserID,
			expectedStatus: 204,
			description:    "return 204 with no content",
			expectedRes:    ``,
		},
		{
			account: types.Account{
				UserID:   testhelpers.CurrentUserID,
				Name:     "fly123",
				AuthType: authType,
			},
			userID:         "fake-user",
			expectedStatus: 404,
			description:    "return 404 if user cant access account",
			expectedRes:    `{"error":{"message":"Account not found","code":"not_found"}}`,
		},
		{
			account: types.Account{
				UserID:   testhelpers.CurrentUserID,
				Name:     "fly123",
				AuthType: authType,
			},
			blockingStudy:  true,
			userID:         testhelpers.CurrentUserID,
			expectedStatus: 409,
			description:    "return a clean 409 when a study still references the account",
			expectedRes:    `{"error":{"message":"This account is still used by one or more studies","code":"account_in_use"}}`,
		},
	}

	for _, tc := range testcases {
		t.Run(fmt.Sprintf("should %s", tc.description),
			func(t *testing.T) {
				testhelpers.DeleteAllStudies(t)
				testhelpers.DeleteAllUsers(t)
				testhelpers.DeleteAllAccounts(t)
				testhelpers.CreateUser(t)
				err := testhelpers.CreateAccounts(t, tc.account, created)
				assert.NoError(err)
				if tc.blockingStudy {
					err := createStudyReferencingCredential(t, tc.account)
					assert.NoError(err)
				}
				res := deleteAccountRequest(t, tc.account, tc.userID)
				assert.Equal(res.StatusCode, tc.expectedStatus)
				assert.Equal(res.Body, tc.expectedRes)
			})
	}

}

func createStudyReferencingCredential(t *testing.T, a types.Account) error {
	t.Helper()
	r := testhelpers.GetRepositories()
	q := `
		INSERT INTO studies (slug, name, user_id, org_id, credentials_entity, credentials_key)
		VALUES ($1, $2, $3, $4, $5, $6)
	`
	_, err := r.Db.Exec(
		q,
		"referencing-study",
		"referencing-study",
		a.UserID,
		testhelpers.TestOrgID,
		a.AuthType,
		a.Name,
	)
	return err
}

func deleteAccountRequest(t *testing.T, a types.Account, uid string) testhelpers.Response {
	t.Helper()
	r := testhelpers.GetRepositories()
	r.User.Create(context.TODO(), uid)
	return testhelpers.PerformDeleteRequest("/accounts", uid, r, a)
}
