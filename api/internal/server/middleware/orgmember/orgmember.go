package orgmember

import (
	"log"
	"net/http"

	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"github.com/vlab-research/vlab/api/internal/server/middleware/auth"
	"github.com/vlab-research/vlab/api/internal/types"
)

// RequireOrgMembership aborts with 404 unless the authenticated caller is a
// member of the organisation named by the :org path parameter. It must run
// after the auth middleware, which puts the caller's claims in the context.
//
// A malformed id, an org that does not exist and an org the caller is not in
// all get the same 404, so the route cannot be used to probe which org ids
// exist.
func RequireOrgMembership(users types.UserRepository) gin.HandlerFunc {
	return func(ctx *gin.Context) {
		notFound := func() {
			ctx.AbortWithStatusJSON(
				http.StatusNotFound,
				gin.H{"error": "organization not found"},
			)
		}

		orgID, err := uuid.Parse(ctx.Param("org"))
		if err != nil {
			notFound()
			return
		}

		ok, err := users.IsOrgMember(ctx, auth.GetUserIdFrom(ctx), orgID.String())
		if err != nil {
			log.Printf("RequireOrgMembership: %v", err)
			ctx.AbortWithStatus(http.StatusInternalServerError)
			return
		}
		if !ok {
			notFound()
			return
		}

		ctx.Next()
	}
}
