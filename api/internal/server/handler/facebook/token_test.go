package facebook_test

import (
	"context"
	"fmt"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/vlab-research/vlab/api/internal/storage"
	"github.com/vlab-research/vlab/api/internal/testhelpers"
)

func TestGenerateTokenHandler(t *testing.T) {
	assert := require.New(t)
	testcases := []struct {
		code           string
		description    string
		expectedStatus int
		expectedRes    string
	}{
		{
			description:    "201 with valid code, echoing no token back",
			code:           "valid",
			expectedStatus: 201,
			expectedRes:    `{"data":{"name":"Facebook","authType":"facebook"}}`,
		},
		{
			description:    "400 with invalid code, without the SDK error",
			code:           "invalid",
			expectedStatus: 400,
			expectedRes:    `{"error":{"message":"The Facebook authorization code could not be exchanged","code":"invalid_request"}}`,
		},
	}
	for _, tc := range testcases {
		t.Run(fmt.Sprintf("should %s", tc.description),
			func(t *testing.T) {
				res := generateTokenRequest(t, tc.code)
				assert.Equal(tc.expectedRes, res.Body)
				assert.Equal(tc.expectedStatus, res.StatusCode)
				assert.NotContains(res.Body, "supersecret")
			})
	}
}

func generateTokenRequest(t *testing.T, code string) testhelpers.Response {
	t.Helper()
	r := testhelpers.GetRepositories()
	r.User.Create(context.TODO(), testhelpers.CurrentUserID)
	return testhelpers.PerformPostRequest(
		"/facebook/token",
		testhelpers.CurrentUserID,
		storage.Repositories{
			Account: testhelpers.GetRepositories().Account,
		},
		struct {
			Code string `json:"code"`
		}{code},
	)
}
