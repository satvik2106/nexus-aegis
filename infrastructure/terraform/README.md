# Terraform (AWS)

Creates the managed backing services for a deployment onto an existing VPC and Kubernetes cluster.
It has been checked with `terraform validate` only. **It has never been applied to an AWS account**, and
applying it creates billable resources.

After applying, once, connect to the database as `nexus_owner` (password in the secret named by
`database_owner_secret_arn`) and create the least-privilege runtime role the application uses:

```sql
CREATE ROLE nexus_app LOGIN PASSWORD '<from your secret store>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE EXTENSION IF NOT EXISTS vector;
```

Then point `NEXUS_DATABASE_URL`, `NEXUS_MIGRATION_DATABASE_URL` and `NEXUS_REDIS_URL` (`rediss://`) at the
outputs, and replace the `postgres` and `redis` resources in `../kubernetes`.
