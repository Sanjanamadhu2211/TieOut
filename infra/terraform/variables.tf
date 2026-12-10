variable "project_name" {
  type    = string
  default = "tieout"
}

variable "team_id" {
  description = "Vercel team that owns the project. Leave null for a personal account."
  type        = string
  default     = null
}

variable "github_repo" {
  type    = string
  default = "Sanjanamadhu2211/TieOut"
}

variable "production_branch" {
  type    = string
  default = "main"
}

variable "framework" {
  description = "Framework preset. Null reads vercel.json from the repo without a preset."
  type        = string
  default     = null
}

variable "domain" {
  description = "Custom production domain. Null skips the domain resource."
  type        = string
  default     = null
}

variable "environment" {
  description = "Variables for production and preview, keyed by name as in infra/VERCEL.md. Set sensitive = true for secrets. Keep the real file out of git."
  type = map(object({
    value     = string
    sensitive = bool
  }))
  sensitive = true
}
