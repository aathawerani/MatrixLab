terraform {
  required_version = ">= 1.8.0"

  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = ">= 18.0.0"
    }
  }

  # The state file records what this configuration manages. It stays on the machine
  # that runs OpenTofu; run.sh sets its path. Never commit it.
  backend "local" {}
}

# The administrator token is read from the GITLAB_TOKEN environment variable.
provider "gitlab" {
  base_url    = "${trimsuffix(local.cfg.gitlab.url, "/")}/api/v4/"
  cacert_file = try(local.cfg.gitlab.ca_file, null)
}
