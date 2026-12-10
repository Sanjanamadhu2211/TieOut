resource "vercel_project" "tieout" {
  name      = var.project_name
  team_id   = var.team_id
  framework = var.framework

  git_repository = {
    type              = "github"
    repo              = var.github_repo
    production_branch = var.production_branch
  }
}

resource "vercel_project_environment_variable" "app" {
  for_each = var.environment

  project_id = vercel_project.tieout.id
  key        = each.key
  value      = each.value.value
  sensitive  = each.value.sensitive
  target     = ["production", "preview"]
}

resource "vercel_project_domain" "production" {
  count = var.domain == null ? 0 : 1

  project_id = vercel_project.tieout.id
  domain     = var.domain
}
