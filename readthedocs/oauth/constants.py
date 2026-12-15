GITHUB = "github"
GITHUB_APP = "githubapp"
GITHUB_WEBHOOK_EVENTS = ["push", "pull_request", "create", "delete"]
GITLAB = "gitlab"
BITBUCKET = "bitbucket"

VCS_PROVIDER_CHOICES = (
    (GITHUB, "GitHub"),
    (GITHUB_APP, "GitHub"),
    (GITLAB, "GitLab"),
    (BITBUCKET, "Bitbucket"),
)
