package auth

import (
	"context"
	"log"
	"net/http"
	"net/url"
	"time"

	jwtmiddleware "github.com/auth0/go-jwt-middleware/v2"
	"github.com/auth0/go-jwt-middleware/v2/jwks"
	"github.com/auth0/go-jwt-middleware/v2/validator"
	"github.com/gin-gonic/gin"
)

// Dashboard sessions require a verified email. Auth0 access tokens carry no
// email claims of their own; a post-login Action adds this one.
const EmailVerifiedClaim = "https://vlab.digital/email_verified"

const emailUnverifiedMessage = "Verify your email address to use Virtual Lab: " +
	"open the link in the verification email we sent you, then sign in again."

// DashboardClaims are the custom claims read from an Auth0 access token.
type DashboardClaims struct {
	EmailVerified *bool `json:"https://vlab.digital/email_verified"`
}

// Validate is required by validator.CustomClaims; the decision on the claim
// is EmailVerification's, so a token is never invalid because of it.
func (c *DashboardClaims) Validate(context.Context) error { return nil }

// EmailVerification decides on a token's claims: "ok", "refuse", or
// "observe" (would refuse, but enforcement is off).
func EmailVerification(claims *DashboardClaims, required bool) string {
	if claims != nil && claims.EmailVerified != nil && *claims.EmailVerified {
		return "ok"
	}
	if required {
		return "refuse"
	}
	if claims != nil && claims.EmailVerified != nil {
		return "observe"
	}
	return "ok"
}

func subjectOf(r *http.Request) string {
	validated, ok := r.Context().Value(jwtmiddleware.ContextKey{}).(*validator.ValidatedClaims)
	if !ok {
		return ""
	}
	return validated.RegisteredClaims.Subject
}

func dashboardClaims(r *http.Request) *DashboardClaims {
	validated, ok := r.Context().Value(jwtmiddleware.ContextKey{}).(*validator.ValidatedClaims)
	if !ok {
		return nil
	}
	claims, _ := validated.CustomClaims.(*DashboardClaims)
	return claims
}

// EnsureValidTokenMiddleware is gin middleware to verify the authenticity of a JWT
// token sent from a client to authenticated endpoints. A token whose email is
// not verified is a 403, not a 401: clients answer 401 by signing in again,
// and a new token carries the same claim until the email is verified.
func EnsureValidTokenMiddleware(domain, audience string, requireEmailVerified bool) gin.HandlerFunc {

	issuerURL, err := url.Parse(domain)
	if err != nil {
		log.Fatalf("EnsureValidTokenMiddleware: failed to parse the issuer url: %v", err)
	}

	provider := jwks.NewCachingProvider(issuerURL, 5*time.Minute)

	validator, err := validator.New(
		provider.KeyFunc,
		validator.RS256,
		issuerURL.String(),
		[]string{audience},
		validator.WithCustomClaims(func() validator.CustomClaims {
			return &DashboardClaims{}
		}),
	)

	if err != nil {
		log.Fatalf(
			"EnsureValidTokenMiddleware: failed to set up the JWT validator: %v", err,
		)
	}

	/*
		This error handler func is required to override the default behaviour of the
		jwtmiddleware which writes to the headers and body of the response upon error.
	*/
	noopErrorHandlerFunc := func(w http.ResponseWriter, r *http.Request, err error) {}
	middleware := jwtmiddleware.New(
		validator.ValidateToken,
		jwtmiddleware.WithErrorHandler(noopErrorHandlerFunc),
	)

	return func(ctx *gin.Context) {
		var encounteredError = true
		var unverified = false

		var handler http.HandlerFunc = func(w http.ResponseWriter, r *http.Request) {
			encounteredError = false
			switch EmailVerification(dashboardClaims(r), requireEmailVerified) {
			case "refuse":
				unverified = true
				return
			case "observe":
				log.Printf("Auth0 token for %s has an unverified email", subjectOf(r))
			}
			ctx.Request = r
			ctx.Next()
		}

		middleware.CheckJWT(handler).ServeHTTP(ctx.Writer, ctx.Request)

		if unverified {
			ctx.AbortWithStatusJSON(
				http.StatusForbidden,
				gin.H{"error": gin.H{"message": emailUnverifiedMessage, "code": "email_unverified"}},
			)
			return
		}

		if encounteredError {
			ctx.AbortWithStatusJSON(
				http.StatusUnauthorized,
				gin.H{"error": "JWT is invalid"},
			)
		}
	}
}

// GetUserIdFrom gets the registered users ID from the gin context
func GetUserIdFrom(ctx *gin.Context) string {
	return ctx.Request.Context().Value(jwtmiddleware.ContextKey{}).(*validator.ValidatedClaims).RegisteredClaims.Subject
}
