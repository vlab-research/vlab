package server_test

import (
	"context"
	"fmt"
	"net/http"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/vlab-research/vlab/api/internal/testhelpers"
)

const outsiderID = "auth0|outsider-not-in-test-org"

// orgRoutes lists every route registered under /:org. A route added to the
// group should be added here too.
var orgRoutes = []struct {
	method string
	path   string
}{
	{http.MethodGet, "/%s/studies"},
	{http.MethodPost, "/%s/studies"},
	{http.MethodGet, "/%s/studies/" + testhelpers.StudySlug},
	{http.MethodGet, "/%s/studies/" + testhelpers.StudySlug + "/segments-progress"},
	{http.MethodGet, "/%s/studies/" + testhelpers.StudySlug + "/conf"},
	{http.MethodPost, "/%s/studies/" + testhelpers.StudySlug + "/conf"},
}

func setupOrgs(t *testing.T) {
	t.Helper()
	testhelpers.DeleteAllStudies(t)
	testhelpers.DeleteAllUsers(t)
	testhelpers.CreateUser(t)
	require.NoError(t, testhelpers.CreateStudy(t, testhelpers.StudySlug, testhelpers.CurrentUserID))

	// The outsider is a real user with an org of their own, as anyone who
	// signs up is.
	_, err := testhelpers.GetRepositories().User.Create(context.TODO(), outsiderID)
	require.NoError(t, err)
}

func TestOrgRoutes_NonMemberGets404(t *testing.T) {
	setupOrgs(t)
	r := testhelpers.GetRepositories()

	for _, rt := range orgRoutes {
		path := fmt.Sprintf(rt.path, testhelpers.TestOrgID)
		t.Run(rt.method+" "+path, func(t *testing.T) {
			res := testhelpers.PerformRequest(path, outsiderID, rt.method, r, map[string]string{"name": "x"})
			require.Equal(t, http.StatusNotFound, res.StatusCode, res.Body)
			require.JSONEq(t, `{"error":"organization not found"}`, res.Body)
		})
	}
}

func TestOrgRoutes_UnknownOrMalformedOrgGets404(t *testing.T) {
	setupOrgs(t)
	r := testhelpers.GetRepositories()

	for _, org := range []string{"11111111-1111-1111-1111-111111111111", "not-a-uuid"} {
		for _, rt := range orgRoutes {
			path := fmt.Sprintf(rt.path, org)
			t.Run(rt.method+" "+path, func(t *testing.T) {
				res := testhelpers.PerformRequest(path, testhelpers.CurrentUserID, rt.method, r, map[string]string{"name": "x"})
				require.Equal(t, http.StatusNotFound, res.StatusCode, res.Body)
				require.JSONEq(t, `{"error":"organization not found"}`, res.Body)
			})
		}
	}
}

func TestOrgRoutes_MemberIsAllowedThrough(t *testing.T) {
	setupOrgs(t)
	r := testhelpers.GetRepositories()

	res := testhelpers.PerformGetRequest(fmt.Sprintf("/%s/studies", testhelpers.TestOrgID), r)
	require.Equal(t, http.StatusOK, res.StatusCode, res.Body)
	require.Contains(t, res.Body, testhelpers.StudySlug)

	res = testhelpers.PerformGetRequest(fmt.Sprintf("/%s/studies/%s", testhelpers.TestOrgID, testhelpers.StudySlug), r)
	require.Equal(t, http.StatusOK, res.StatusCode, res.Body)
}
