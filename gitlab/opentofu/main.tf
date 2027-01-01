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
  # A team marked `gitlab: false` (project managers, say) lives only in the other tools.
  # People who are in no other team get nothing in GitLab: no account, no membership.
  gitlab_teams = { for team, spec in local.cfg.teams : team => try(spec.members, []) if try(spec.gitlab, true) }
  outside_gitlab = setsubtract(
    flatten([for team, spec in local.cfg.teams : try(spec.members, []) if !try(spec.gitlab, true)]),
    flatten(values(local.gitlab_teams)),
  )
  users = { for u in try(local.cfg.users, []) : u.username => u if !contains(local.outside_gitlab, u.username) }

  # Top-level paths GitLab refuses for groups.
  reserved_top_level = [
    "-", ".well-known", "404.html", "422.html", "500.html", "502.html", "503.html", "admin", "api",
    "apple-touch-icon.png", "assets", "dashboard", "deploy.html", "explore", "favicon.ico",
    "favicon.png", "files", "groups", "health_check", "help", "import", "jwt", "login", "oauth",
    "profile", "projects", "public", "robots.txt", "s", "search", "sitemap", "sitemap.xml",
    "sitemap.xml.gz", "slash-command-logo.png", "snippets", "unsubscribes", "uploads", "users", "v2",
  ]

  top_groups = {
    teams     = { path = local.g.teams, creation = "noone", open = false }
    products  = { path = local.g.products, creation = "maintainer", open = false }
    customers = { path = local.g.customers, creation = "maintainer", open = false }
    sandbox   = { path = local.g.sandbox, creation = "developer", open = true }
    admin     = { path = local.g.admin, creation = "maintainer", open = false }
  }

  # Teams: the configured ones, plus one per isolated customer.
  teams = merge(
    local.gitlab_teams,
    { for cust, entry in local.customers : cust => [
      for member in try(entry.members, []) : member if !contains(local.outside_gitlab, member)
    ] if try(entry.isolated, false) },
  )
  # A member's role inside the team group caps what an invitation of that team can give:
  # GitLab grants the lower of "role in the team" and "role the team was invited with".
  # So members hold the highest role their team is invited with anywhere.
  role_rank = { guest = 10, reporter = 20, developer = 30, maintainer = 40 }
  team_role = {
    for team, members in local.teams : team => max(30, [
      for area, grants in local.cfg.access : local.role_rank[try(grants[team], "developer")]
    ]...) >= 40 ? "maintainer" : "developer"
  }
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
  # ---- policy pipeline and repository skeleton
  policy_dir     = "${path.module}/../policy"
  skeleton_dir   = "${path.module}/../skeleton"
  policy_project = "ci-policy"
  policy_file    = "policy.gitlab-ci.yml"
  policy_image   = try(local.cfg.policy.image, "python:3.12-alpine")
  agent_team     = try(local.cfg.policy.agent_team, "agents")
  # Whether a rule that is added or changed needs a review record (policy.review_record).
  review_record = try(local.cfg.policy.review_record, false) == true ? "required" : ""
  # The local model that compares rule statements (policy.review_model). Without it the
  # spec-review job says that no model is configured, and passes.
  model_url       = try(tostring(local.cfg.policy.review_model.url), "")
  model_name      = try(tostring(local.cfg.policy.review_model.name), "")
  model_max_pairs = try(tostring(local.cfg.policy.review_model.max_pairs), "40")
  # People who may approve their own merge requests, each for the paths named (default: nobody).
  own_approval = [for e in try(local.cfg.policy.own_approval[*], []) :
  { person = tostring(e.person), paths = [for p in e.paths : tostring(p)] }]

  # Files every new product repository starts with. Seeded once; later changes go
  # through merge requests in the product, like any other change.
  skeleton_files = [
    ".gitlab-ci.yml",
    ".gitlab/protected-paths.yml",
    ".gitlab/merge_request_templates/Default.md",
    ".gitlab/merge_request_templates/Fix.md",
    ".gitlab/merge_request_templates/Customer-change.md",
    ".gitlab/merge_request_templates/Patch.md",
    ".gitlab/merge_request_templates/Guardrail-change.md",
    "AGENTS.md",
    "docs/specs/README.md",
    "docs/adr/README.md",
    "docs/fitness/README.md",
    "docs/specs/SPEC-000-example.md",
    "docs/adr/ADR-000-example.md",
    "docs/fitness/FF-000-example.md",
    "docs/decisions.md",
    "docs/support/README.md",
    "docs/support/services.md",
    "docs/support/logs.md",
    "docs/support/diagnostics.md",
    "docs/support/known-issues.md",
    "CHANGELOG.md",
    "tests/acceptance/README.md",
    "tests/architecture/README.md",
    "db/changelog/README.md",
    "flags.yml",
  ]
  product_skeleton = merge([
    for product, spec in local.cfg.products : {
      for f in local.skeleton_files : "${product}:${f}" => { project = product, file = f }
    }
  ]...)

  # Every repository that holds code: products and customer forks.
  code_projects = merge(
    { for product, spec in local.cfg.products : "products/${product}" => { kind = "product", key = product } },
    { for key, fork in local.forks : "customers/${key}" => { kind = "fork", key = key } },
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
  # GitLab refuses to send notifications to addresses on its own network unless they are named
  # here. Needed only where the chat is reached by a private address (a lab).
  outbound_local_requests_whitelist = try(local.instance.allow_local_requests_to, null)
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

  # The sandbox is for work in progress, so that nothing lives only on a laptop: whoever may
  # create a project there must also be able to fill it. Without this, a new project gets the
  # instance default (only Maintainers push to the default branch) and a developer cannot push
  # the first commit into the project they have just created. History stays safe: no force
  # push. Products and customers are not touched; their branches are protected one by one below.
  dynamic "default_branch_protection_defaults" {
    for_each = each.value.open ? [1] : []
    content {
      allowed_to_push            = ["developer"]
      allow_force_push           = false
      allowed_to_merge           = ["developer"]
      developer_can_initial_push = true
    }
  }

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
  access_level = local.team_role[each.value.team]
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
  ci_config_path         = "${local.policy_file}@${local.g.admin}/${local.policy_project}"

  merge_method                                     = local.merge_settings.method
  only_allow_merge_if_pipeline_succeeds            = local.merge_settings.pipelines
  only_allow_merge_if_all_discussions_are_resolved = local.merge_settings.threads
  remove_source_branch_after_merge                 = local.merge_settings.delete

  lifecycle {
    prevent_destroy = true
    # gitlab/release.py writes the latest version into the description.
    ignore_changes = [description]
  }
}

resource "gitlab_project" "fork" {
  for_each = local.forks

  name                   = each.value.product
  namespace_id           = gitlab_group.customer[each.value.customer].id
  forked_from_project_id = gitlab_project.product[each.value.product].id
  visibility_level       = "private"
  ci_config_path         = "${local.policy_file}@${local.g.admin}/${local.policy_project}"

  merge_method                                     = local.merge_settings.method
  only_allow_merge_if_pipeline_succeeds            = local.merge_settings.pipelines
  only_allow_merge_if_all_discussions_are_resolved = local.merge_settings.threads
  remove_source_branch_after_merge                 = local.merge_settings.delete

  # A fork copies the product as it is at that moment: wait for the skeleton.
  depends_on = [gitlab_repository_file.skeleton]

  lifecycle {
    prevent_destroy = true
    # gitlab/release.py writes what is in production into the description, and makes the
    # customer branch the one the repository opens on.
    ignore_changes = [description, default_branch]
  }
}

# Optional, per customer (`deployment: true`): a home for what belongs to the customer but to
# no single product, such as environment settings and deployment scripts.
resource "gitlab_project" "deployment" {
  for_each = { for cust, entry in local.customers : cust => entry if try(entry.deployment, false) }

  name                   = "deployment"
  namespace_id           = gitlab_group.customer[each.key].id
  visibility_level       = "private"
  initialize_with_readme = true

  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ policy pipeline

# Holds the pipeline every code repository runs. Only administrators can change it;
# every team can read it, because GitLab reads it on behalf of whoever starts a pipeline.
resource "gitlab_project" "ci_policy" {
  name                   = local.policy_project
  description            = "Generated policy pipeline. Do not edit here; see the MatrixLab repository."
  namespace_id           = gitlab_group.top["admin"].id
  visibility_level       = "private"
  initialize_with_readme = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "gitlab_project_share_group" "ci_policy" {
  for_each = local.teams

  project      = gitlab_project.ci_policy.id
  group_id     = gitlab_group.team[each.key].id
  group_access = "reporter"
}

resource "gitlab_repository_file" "ci_policy" {
  project        = gitlab_project.ci_policy.id
  branch         = "main"
  file_path      = local.policy_file
  encoding       = "base64"
  commit_message = "Update the policy pipeline (generated by MatrixLab)"
  content = base64encode(templatefile("${local.policy_dir}/pipeline.gitlab-ci.yml.tftpl", {
    image      = local.policy_image
    agent_team = local.agent_team
    # Only the teams from the file: customer teams are not published to every pipeline.
    teams_json = jsonencode(local.gitlab_teams)
    script     = indent(6, trimspace(file("${local.policy_dir}/policy_check.py")))

    # Who may approve their own merge request, and for which paths (policy.own_approval).
    own_approval_json = jsonencode(local.own_approval)

    spec_script     = indent(6, trimspace(file("${local.policy_dir}/spec_check.py")))
    # The platform's part of AGENTS.md, which every product keeps word for word (spec-checks compares).
    agents_text     = indent(6, trimspace(file("${local.skeleton_dir}/AGENTS.md")))
    review_script   = indent(6, trimspace(file("${local.policy_dir}/spec_review.py")))
    model_url       = local.model_url
    model_name      = local.model_name
    model_max_pairs = local.model_max_pairs
    review_record   = local.review_record
    publish_script  = indent(6, trimspace(file("${local.policy_dir}/publish_documents.py")))
    announce_script = indent(6, trimspace(file("${local.policy_dir}/announce_release.py")))
    products_group  = local.g.products
    customers_group = local.g.customers
  }))
}

# The skeleton is seeded once. "[skip ci]" keeps these commits from starting pipelines.
resource "gitlab_repository_file" "skeleton" {
  for_each = local.product_skeleton

  project        = gitlab_project.product[each.value.project].id
  branch         = "main"
  file_path      = each.value.file
  encoding       = "base64"
  content        = filebase64("${local.skeleton_dir}/${each.value.file}")
  commit_message = "Add ${each.value.file} from the MatrixLab skeleton [skip ci]"

  lifecycle {
    ignore_changes = [content, commit_message]
  }
}

# The approval gate reads the merge request with a token that can only read its own
# project. A developer who extracted it would gain nothing they do not already have.
resource "gitlab_project_access_token" "gate" {
  for_each = local.code_projects

  project      = each.value.kind == "product" ? gitlab_project.product[each.value.key].id : gitlab_project.fork[each.value.key].id
  name         = "matrix-approval-gate"
  access_level = "reporter"
  scopes       = ["read_api"]

  rotation_configuration = {
    expiration_days    = 180
    rotate_before_days = 30
  }
}

resource "gitlab_project_variable" "gate" {
  for_each = local.code_projects

  project     = each.value.kind == "product" ? gitlab_project.product[each.value.key].id : gitlab_project.fork[each.value.key].id
  key         = "MATRIX_GATE_TOKEN"
  value       = gitlab_project_access_token.gate[each.key].token
  description = "Read-only token for the approval-gate job. Managed by MatrixLab."
  masked      = true
  protected   = false
  raw         = true
}

# ------------------------------------------------------------------ publishing to the documents system

# The account release pipelines use to write to Nextcloud (documents.publish in the file).
# nextcloud/configure.py creates the account and keeps its app password in a root-only file;
# here it becomes a variable that only pipelines on protected refs can read. Version tags are
# protected, so a merge request pipeline never sees it.
locals {
  publish       = try(local.cfg.documents.publish, null)
  publish_token = try(local.publish.token_file, "/nonexistent/matrix-documents-token")
  publish_on    = fileexists(local.publish_token)
  publish_variables = merge([
    for area in(local.publish_on ? ["products", "customers"] : []) : {
      "${area}/MATRIX_DOCS_URL"    = { group = area, key = "MATRIX_DOCS_URL", value = local.publish.url, secret = false }
      "${area}/MATRIX_DOCS_USER"   = { group = area, key = "MATRIX_DOCS_USER", value = local.publish.user, secret = false }
      "${area}/MATRIX_DOCS_FOLDER" = { group = area, key = "MATRIX_DOCS_FOLDER", value = try(local.cfg.documents.folder, "Engineering"), secret = false }
      # The password itself is read in the resource, marked sensitive, so that no preview or
      # apply ever prints it (a secret may not be part of a for_each map).
      "${area}/MATRIX_DOCS_PASSWORD" = { group = area, key = "MATRIX_DOCS_PASSWORD", value = "", secret = true }
    }
  ]...)
}

resource "gitlab_group_variable" "publish" {
  for_each = local.publish_variables

  group       = gitlab_group.top[each.value.group].id
  key         = each.value.key
  value       = each.value.secret ? sensitive(trimspace(file(local.publish_token))) : each.value.value
  description = "Documents account for release pipelines. Managed by MatrixLab."
  protected   = true
  masked      = each.value.secret
  raw         = true
}

# ------------------------------------------------------------------ chat

# mattermost/configure.py makes one incoming webhook per channel and keeps their addresses in a
# root-only file (chat.webhook_file). An address lets whoever has it post to that channel, so
# it is handled as a secret: marked sensitive wherever it is used, never part of a for_each map.
#
#   product  -> merge requests and failed pipelines in <product>-dev, releases in the releases channel
#   customer -> all of it in that customer's private channel
locals {
  chat        = try(local.cfg.chat, null)
  chat_file   = local.chat == null ? "/nonexistent/matrix-chat-webhooks" : try(local.chat.webhook_file, "/etc/matrix-platform/mattermost-webhooks.json")
  chat_hooks  = try(jsondecode(file(local.chat_file)), {})
  chat_names  = keys(local.chat_hooks)
  chat_suffix = try(local.chat.product_channels.suffix, "-dev")
  chat_prefix = try(local.chat.customer_channels.prefix, "cust-")
  chat_projects = {
    for path, p in local.code_projects : path => {
      kind    = p.kind
      key     = p.key
      events  = p.kind == "product" ? "${p.key}${local.chat_suffix}" : "${local.chat_prefix}${try(local.forks[p.key].customer, "")}"
      release = p.kind == "product" ? try(local.chat.release_channel, "releases") : "${local.chat_prefix}${try(local.forks[p.key].customer, "")}"
    }
  }
  chat_events   = { for path, p in local.chat_projects : path => p if contains(local.chat_names, p.events) }
  chat_releases = { for path, p in local.chat_projects : path => p if contains(local.chat_names, p.release) }
}

resource "gitlab_project_integration_mattermost" "chat" {
  for_each = local.chat_events

  project  = each.value.kind == "product" ? gitlab_project.product[each.value.key].id : gitlab_project.fork[each.value.key].id
  webhook  = sensitive(local.chat_hooks[each.value.events])
  username = "GitLab"

  merge_requests_events        = true
  pipeline_events              = true
  notify_only_broken_pipelines = true
  branches_to_be_notified      = "default_and_protected"

  push_events                = false
  tag_push_events            = false
  issues_events              = false
  confidential_issues_events = false
  note_events                = false
  confidential_note_events   = false
  wiki_page_events           = false

  # The address is checked when it is saved: the allow-list must be in place first.
  depends_on = [gitlab_application_settings.this]
}

# Where the announce-release job posts. Protected: only pipelines of protected tags get it.
resource "gitlab_project_variable" "chat" {
  for_each = local.chat_releases

  project     = each.value.kind == "product" ? gitlab_project.product[each.value.key].id : gitlab_project.fork[each.value.key].id
  key         = "MATRIX_CHAT_URL"
  value       = sensitive(local.chat_hooks[each.value.release])
  description = "Chat channel for release announcements. Managed by MatrixLab."
  masked      = true
  protected   = true
  raw         = true
}

# ------------------------------------------------------------------ planning
#
# OpenProject shows a merge request on the work package it names (OP#123 in its title or
# description). For that, every repository reports its merge requests, comments and pipelines
# to OpenProject, with the access token of the account openproject/configure.py made for this
# and left in a root-only file (planning.gitlab.token_file). The token travels in a request
# header: GitLab never shows it again, not even to the maintainers of the project.

locals {
  planning      = try(local.cfg.planning, null)
  planning_file = try(local.planning.gitlab, null) == null ? "/nonexistent/matrix-planning-token" : try(local.planning.gitlab.token_file, "/etc/matrix-platform/openproject-gitlab-token")
  planning_key  = try(trimspace(file(local.planning_file)), "")
  planning_url  = try(trimsuffix(local.planning.publish_url, "/"), "")
  planning_hooks = {
    for path, p in local.code_projects : path => p if local.planning_key != "" && local.planning_url != ""
  }
}

resource "gitlab_project_hook" "planning" {
  for_each = local.planning_hooks

  project     = each.value.kind == "product" ? gitlab_project.product[each.value.key].id : gitlab_project.fork[each.value.key].id
  name        = "OpenProject"
  description = "Shows merge requests on the work packages they name (OP#123). Managed by MatrixLab."
  # The token travels in a header, which GitLab never shows again once saved. (As a masked
  # part of the address it would be simpler, but provider 19.6 does not send the masking and
  # the token then sits readable in the webhook's settings.)
  url = "${local.planning_url}/webhooks/gitlab"
  custom_headers = [
    { key = "X-OpenProject-API-Key", value = sensitive(local.planning_key) },
  ]

  merge_requests_events   = true
  note_events             = true
  push_events             = true
  issues_events           = true
  pipeline_events         = true
  enable_ssl_verification = startswith(local.planning_url, "https://")

  # The address is checked when it is saved: the allow-list must be in place first.
  depends_on = [gitlab_application_settings.this]
}

# ------------------------------------------------------------------ protections

resource "gitlab_branch_protection" "product" {
  for_each = local.product_branch_rules

  project            = gitlab_project.product[each.value.project].id
  branch             = each.value.pattern
  push_access_level  = local.level[each.value.push]
  merge_access_level = local.level[each.value.merge]
  allow_force_push   = false

  # The skeleton is committed before main is closed to direct pushes.
  depends_on = [gitlab_repository_file.skeleton]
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
