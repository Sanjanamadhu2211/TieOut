# Vercel infra for TieOut

Terraform for the Vercel side of TieOut: the project linked to GitHub, production and preview
environment variables, and an optional custom domain. Read `infra/VERCEL.md` first for the runbook.

## Scope

- Managed here: `vercel_project`, `vercel_project_environment_variable` (production and preview),
  `vercel_project_domain` (when `domain` is set).
- Manual: the Neon database and its `DATABASE_URL` and `DATABASE_URL_UNPOOLED`. Add Neon in the
  Vercel Storage or Marketplace page. Migrations stay manual (`uv run alembic upgrade head`).
- Not here: Grafana dashboards. Traces go out over OTLP and there is no metrics store to chart.
- Not here: AWS. The deploy target is Vercel only.

## Services layout

`vercel.json` at the repo root declares the `services` (frontend and backend). The provider's
`framework` argument is free text and its docs do not mention `services`, so this module does not
set a preset. The project reads `vercel.json` from the repo. If the first deploy does not pick up
both services, set the Services framework preset in the dashboard or with `vercel project update`,
then record the preset here. This has not been checked against a live project.

## Use

1. Install Terraform 1.5 or newer.
2. Export the API token, which the provider reads from the environment. Do not put it in a file:
   `export VERCEL_API_TOKEN=...`
3. `cp terraform.tfvars.example terraform.tfvars` and fill in the values. Secrets are variables with
   `sensitive = true` and no default. `terraform.tfvars` is gitignored.
4. `terraform init`, `terraform plan`, `terraform apply`.

State holds variable values, including secrets. Keep it out of git, and use an encrypted remote
backend if it is shared. No backend is configured here.

## Checks

`terraform fmt -check` and `terraform validate` (after `terraform init -backend=false`) are the
checks that run without credentials.
