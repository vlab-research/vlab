## Deploying

The chart in `devops/helm` is installed as release `vlab` in namespace `vprod`,
from `devops/`:

```
helm upgrade vlab helm -f values/toixo-prod.yaml -n vprod
```

It refuses to render under any other release name. Release `gbv` in the same
namespace is the Fly platform (CockroachDB, Kafka topics, replybot and the
rest) and is deployed from the fly repo's `devops/vlab` chart, never from this
one: upgrading `gbv` with this chart deletes every Fly resource it does not
render.

## Databases

We currently use [CockroachDB](1) as our database, In order to facilate our
database migrations we have opted to use [go-migrate](2). This allows us to keep
schema changes in an ordered manner.

### Makefile Targets

```bash
$ make
help:       Show help for each of the Makefile recipes
migration:  Create a new migration file [name: required]
seed:       Create new seed file [name: required]
test-db:    Runs a test db used for the API tests 
```

### Creating a new migration

In order to create a new migration run:

```bash
make migration name=$MIGRATION_NAME
```
> A small note on this command, as we use docker and docker volumes to
generate this, there is a good change the files will be created in a read only
mode (specifically if you are using a linux machine). You will need to save them with sudo or admin

You will find a new migration file in the [migrations](./migrations) directory.
Please make sure to create the UP  and DOWN (rollback) migrations as well as
keep in mind that all migrations should try to be idempotent and backwards
compatible

### Creating a new seed

In order to create a new seed run:

```bash
make seed name=$MIGRATION_NAME
```
> A small note on this command, as we use docker and docker volumes to
generate this, there is a good change the files will be created in a read only
mode (specifically if you are using a linux machine). You will need to save them with sudo or admin

You will find a new seed file in the [seeds](./seeds) directory. Please be
mindful to fill in the UP and DOWN files, UP should create the seed and DOWN
should delete the seeds.

[1]: https://www.cockroachlabs.com/docs/
[2]: https://github.com/golang-migrate/migrate

### Applying migrations on deploy

`helm upgrade` applies any pending schema migrations automatically. The
pre-upgrade hook (`devops/helm/templates/migrations.yaml`, Job
`vlab-apply-migrations`) runs `migrate up` from the `vlab-migrations` image
before new pods roll, and aborts the upgrade if a migration fails. Bump
`migrations.tag` in `devops/values/<env>.yaml` together with the app tags.

#### Secure-mode credentials

CockroachDB requires a client certificate for `root`, so the hook does not use
it. It connects as the `vlab` user (ALL on database `vlab`) with the password
read from the `cockroach-users` Secret, key `vlab`, into the `DB_PASSWORD` env
var. The target is set by `db.user` and `db.passwordSecret.{name,key}` in the
values file. To check connectivity without changing schema, run a one-off pod
with the same image, env and URL and the `version` command in place of `up`.

