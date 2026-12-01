# GitLab operating policy as OpenTofu configuration.
#
# Everything is driven by one YAML file (see ../platform.example.yml):
#
#   sudo bash gitlab/opentofu/run.sh plan  gitlab/platform.example.yml
#   sudo bash gitlab/opentofu/run.sh apply gitlab/platform.example.yml
#
# Groups, projects and users carry prevent_destroy: removing one from the YAML file makes
# the plan fail instead of deleting it. Deleting is always a deliberate, separate act.

variable "config_file" {
  type        = string
  description = "Absolute path of the platform YAML file."
}

locals {
  cfg      = yamldecode(file(var.config_file))
  g        = local.cfg.groups
  instance = try(local.cfg.instance, {})

  # YAML role names -> GitLab protected-branch access levels
  level = { none = "no one", developer = "developer", maintainer = "maintainer" }

  # Omit the customers / users keys entirely if there are none.
  customers = try(local.cfg.customers, {})
  users     = { for u in try(local.cfg.users, []) : u.username => u }

  # Top-level paths GitLab refuses for groups.
  reserved_top_level = [
    "-", ".well-known", "404.html", "422.html", "500.html", "502.html", "503.html", "admin", "api",
    "apple-touch-icon.png", "assets", "dashboard", "deploy.html", "explore", "favicon.ico",
    "favicon.png", "files", "groups", "health_check", "help", "import", "jwt", "login", "oauth",
    "profile", "projects", "public", "robots.txt", "s", "search", "sitemap", "sitemap.xml",
    "sitemap.xml.gz", "slash-command-logo.png", "snippets", "unsubscribes", "uploads", "users", "v2",
  ]

  top_groups = {
    teams     = { path = local.g.teams, creation = "noone" }
    products  = { path = local.g.products, creation = "maintainer" }
    customers = { path = local.g.customers, creation = "maintainer" }
    sandbox   = { path = local.g.sandbox, creation = "developer" }
    admin     = { path = local.g.admin, creation = "maintainer" }
  }

  # Teams: the configured ones, plus one per isolated customer.
  teams = merge(
    { for team, spec in local.cfg.teams : team => try(spec.members, []) },
    { for cust, entry in local.customers : cust => try(entry.members, []) if try(entry.isolated, false) },
  )
  memberships = merge([
    for team, members in local.teams : {
      for username in members : "${team}/${username}" => { team = team, username = username }
    }
  ]...)
  external_usernames = toset([
    for key, m in local.memberships : m.username if !contains(keys(local.users), m.username)
  ])

  # Which team is invited where.
  area_shares = merge([
    for area, grants in local.cfg.access : {
      for team, role in grants : "${area}/${team}" => { area = area, team = team, role = role }
    }
  ]...)
  customer_team = {
    for cust, entry in local.customers :
    cust => try(entry.isolated, false) ? cust : try(local.cfg.customer_default_team, "")
  }

  group_labels = merge([
    for area in ["products", "customers"] : {
      for label in try(local.cfg.labels, []) : "${area}/${label.name}" => merge(label, { area = area })
    }
  ]...)

  merge_settings = {
    method    = local.cfg.merge.method
    pipelines = try(local.cfg.merge.pipelines_must_succeed, true)
    threads   = try(local.cfg.merge.threads_must_resolve, true)
    delete    = try(local.cfg.merge.delete_source_branch, true)
  }

  # One fork per customer per product.
  forks = merge([
    for cust, entry in local.customers : {
      for product, releases in try(entry.products, {}) :
      "${cust}/${product}" => { customer = cust, product = product, releases = releases }
    }
  ]...)

  branch_prefix = try(local.cfg.branches.customer_branch_prefix, "customer/")

  product_branch_rules = merge([
    for product, spec in local.cfg.products : {
      for rule in try(local.cfg.branches.product, []) :
      "${product}:${rule.pattern}" => { project = product, pattern = rule.pattern, push = rule.push, merge = rule.merge }
    }
  ]...)
  fork_branch_rules = merge(
    merge([
      for key, fork in local.forks : {
        for rule in try(local.cfg.branches.customer, []) :
        "${key}:${rule.pattern}" => { project = key, pattern = rule.pattern, push = rule.push, merge = rule.merge }
      }
    ]...),
    # A retired release line is locked: nobody can push or merge. It is never deleted.
    merge([
      for key, fork in local.forks : {
        for release, state in fork.releases :
        "${key}:${local.branch_prefix}${release}" => {
          project = key, pattern = "${local.branch_prefix}${release}", push = "none", merge = "none"
        } if state == "retired"
      }
    ]...),
  )
  product_tag_rules = merge([
    for product, spec in local.cfg.products : {
      for rule in try(local.cfg.branches.tags, []) :
      "${product}:${rule.pattern}" => { project = product, pattern = rule.pattern, create = rule.create }
    }
  ]...)
  fork_tag_rules = merge([
    for key, fork in local.forks : {
      for rule in try(local.cfg.branches.tags, []) :
      "${key}:${rule.pattern}" => { project = key, pattern = rule.pattern, create = rule.create }
    }
  ]...)
}

# ------------------------------------------------------------------ instance

resource "gitlab_application_settings" "this" {
  signup_enabled                    = try(local.instance.signup_enabled, null)
  restricted_visibility_levels      = try(local.instance.restrict_public_visibility, false) ? ["public"] : []
  default_projects_limit            = try(local.instance.users_can_create_projects, true) ? null : 0
  can_create_group                  = try(local.instance.users_can_create_groups, null)
  require_two_factor_authentication = try(local.instance.require_two_factor, null)
  two_factor_grace_period           = try(local.instance.require_two_factor, false) ? try(local.instance.two_factor_grace_hours, 48) : null
}

# ------------------------------------------------------------------ users

# Optional accounts (labs, bot accounts). They get a random password that is not stored.
resource "gitlab_user" "managed" {
  for_each = local.users

  username              = each.key
  name                  = each.value.name
  email                 = each.value.email
  force_random_password = true
  skip_confirmation     = true
  projects_limit        = 0
  can_create_group      = false

  lifecycle {
    prevent_destroy = true
  }
}

# Team members whose accounts were created by hand.
data "gitlab_user" "external" {
  for_each = local.external_usernames
  username = each.key
}

locals {
  user_id = merge(
    { for username, user in gitlab_user.managed : username => user.id },
    { for username, user in data.gitlab_user.external : username => user.id },
  )
}

# ------------------------------------------------------------------ groups

resource "gitlab_group" "top" {
  for_each = local.top_groups

  name                   = each.value.path
  path                   = each.value.path
  visibility_level       = "private"
  project_creation_level = each.value.creation

  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = !contains(local.reserved_top_level, lower(each.value.path))
      error_message = "groups.${each.key}: '${each.value.path}' is a name GitLab reserves; choose another."
    }
  }
}

resource "gitlab_group" "team" {
  for_each = local.teams

  name                   = each.key
  path                   = each.key
  parent_id              = gitlab_group.top["teams"].id
  visibility_level       = "private"
  project_creation_level = "noone"

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_group" "customer" {
  for_each = local.customers

  name                   = each.key
  path                   = each.key
  parent_id              = gitlab_group.top["customers"].id
  visibility_level       = "private"
  project_creation_level = "maintainer"

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_group_membership" "team" {
  for_each = local.memberships

  group_id     = gitlab_group.team[each.value.team].id
  user_id      = local.user_id[each.value.username]
  access_level = "developer"
}

resource "gitlab_group_share_group" "area" {
  for_each = local.area_shares

  group_id       = gitlab_group.top[each.value.area].id
  share_group_id = gitlab_group.team[each.value.team].id
  group_access   = each.value.role
}

resource "gitlab_group_share_group" "customer" {
  for_each = { for cust, team in local.customer_team : cust => team if team != "" }

  group_id       = gitlab_group.customer[each.key].id
  share_group_id = gitlab_group.team[each.value].id
  group_access   = "developer"
}

resource "gitlab_group_label" "this" {
  for_each = local.group_labels

  group       = gitlab_group.top[each.value.area].id
  name        = each.value.name
  color       = try(each.value.color, "#6699cc")
  description = try(each.value.description, "")
}

# ------------------------------------------------------------------ projects

resource "gitlab_project" "platform_config" {
  name                   = "platform-config"
  namespace_id           = gitlab_group.top["admin"].id
  visibility_level       = "private"
  initialize_with_readme = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_project" "product" {
  for_each = local.cfg.products

  name                   = each.key
  namespace_id           = gitlab_group.top["products"].id
  visibility_level       = "private"
  initialize_with_readme = true

  merge_method                                     = local.merge_settings.method
  only_allow_merge_if_pipeline_succeeds            = local.merge_settings.pipelines
  only_allow_merge_if_all_discussions_are_resolved = local.merge_settings.threads
  remove_source_branch_after_merge                 = local.merge_settings.delete

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_project" "fork" {
  for_each = local.forks

  name                   = each.value.product
  namespace_id           = gitlab_group.customer[each.value.customer].id
  forked_from_project_id = gitlab_project.product[each.value.product].id
  visibility_level       = "private"

  merge_method                                     = local.merge_settings.method
  only_allow_merge_if_pipeline_succeeds            = local.merge_settings.pipelines
  only_allow_merge_if_all_discussions_are_resolved = local.merge_settings.threads
  remove_source_branch_after_merge                 = local.merge_settings.delete

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_project" "deployment" {
  for_each = local.customers

  name                   = "deployment"
  namespace_id           = gitlab_group.customer[each.key].id
  visibility_level       = "private"
  initialize_with_readme = true

  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ protections

resource "gitlab_branch_protection" "product" {
  for_each = local.product_branch_rules

  project            = gitlab_project.product[each.value.project].id
  branch             = each.value.pattern
  push_access_level  = local.level[each.value.push]
  merge_access_level = local.level[each.value.merge]
  allow_force_push   = false
}

resource "gitlab_branch_protection" "fork" {
  for_each = local.fork_branch_rules

  project            = gitlab_project.fork[each.value.project].id
  branch             = each.value.pattern
  push_access_level  = local.level[each.value.push]
  merge_access_level = local.level[each.value.merge]
  allow_force_push   = false
}

resource "gitlab_tag_protection" "product" {
  for_each = local.product_tag_rules

  project             = gitlab_project.product[each.value.project].id
  tag                 = each.value.pattern
  create_access_level = local.level[each.value.create]
}

resource "gitlab_tag_protection" "fork" {
  for_each = local.fork_tag_rules

  project             = gitlab_project.fork[each.value.project].id
  tag                 = each.value.pattern
  create_access_level = local.level[each.value.create]
}
