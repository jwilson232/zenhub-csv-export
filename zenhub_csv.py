"""
ZenHub CSV Exporter

Usage:
    python zenhub_csv.py --list-workspaces
    python zenhub_csv.py
"""

import argparse
import csv
import os
import sys
import time
from datetime import datetime

import requests
from dotenv import load_dotenv

load_dotenv()

GRAPHQL_ENDPOINT = "https://api.zenhub.com/public/graphql"

QUERY_VIEWER = """
query ListWorkspaces {
  viewer {
    id
    name
    zenhubOrganizations {
      nodes {
        name
        workspaces {
          nodes {
            id
            name
            description
          }
        }
      }
    }
  }
}
"""

QUERY_ISSUES = """
query GetIssues($workspaceId: ID!, $after: String) {
  workspace(id: $workspaceId) {
    id
    name
    issues(first: 100, after: $after) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        title
        body
        state
        htmlUrl
        assignees {
          nodes {
            login
          }
        }
        labels {
          nodes {
            name
          }
        }
        pullRequest
        pipelineIssue(workspaceId: $workspaceId) {
          pipeline {
            name
          }
        }
        repository {
          name
          ownerName
        }
      }
    }
  }
}
"""


def graphql_request(token: str, query: str, variables: dict | None = None) -> dict:
    """Execute a GraphQL query against the ZenHub API with retry on 429."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload: dict[str, object] = {"query": query}
    if variables:
        payload["variables"] = variables

    max_retries = 5
    for _ in range(max_retries):
        response = requests.post(GRAPHQL_ENDPOINT, json=payload, headers=headers)

        if response.status_code == 429:
            retry_after = int(response.headers.get("Retry-After", 10))
            print(f"  Rate limited. Retrying in {retry_after}s...", file=sys.stderr)
            time.sleep(retry_after)
            continue

        if response.status_code == 401:
            print(
                "Error: Unauthorized. Check your ZENHUB_TOKEN is valid.",
                file=sys.stderr,
            )
            sys.exit(1)

        if not response.ok:
            print(
                f"Error: HTTP {response.status_code} from ZenHub API:\n{response.text}",
                file=sys.stderr,
            )
            sys.exit(1)

        data = response.json()

        if "errors" in data:
            print("GraphQL errors:", file=sys.stderr)
            for err in data["errors"]:
                print(f"  - {err.get('message', err)}", file=sys.stderr)
            sys.exit(1)

        return data.get("data", {})

    print("Error: Max retries exceeded due to rate limiting.", file=sys.stderr)
    sys.exit(1)


def list_workspaces(token: str) -> None:
    """Print all workspaces accessible to the authenticated user."""
    data = graphql_request(token, QUERY_VIEWER)
    viewer = data.get("viewer")
    if not viewer:
        print("Error: Could not retrieve viewer data.", file=sys.stderr)
        sys.exit(1)

    name = viewer.get("name") or viewer["id"]
    print(f"Authenticated as: {name} (id: {viewer['id']})\n")

    orgs = viewer.get("zenhubOrganizations", {}).get("nodes", [])
    workspaces = []
    for org in orgs:
        for ws in org.get("workspaces", {}).get("nodes", []):
            workspaces.append((org.get("name", ""), ws))

    if not workspaces:
        print("No workspaces found for this account.")
        return

    print(f"{'ID':<30}  {'Org':<20}  {'Name'}")
    print("-" * 80)
    for org_name, ws in workspaces:
        desc = f"  ({ws['description']})" if ws.get("description") else ""
        print(f"{ws['id']:<30}  {org_name:<20}  {ws['name']}{desc}")

    print(f"\nTotal: {len(workspaces)} workspace(s)")
    print("\nUse --workspace-id <ID> to export issues from a workspace.")


def fetch_all_issues(token: str, workspace_id: str) -> list:
    """Paginate through all issues in a workspace and return them as a list."""
    issues = []
    after = None
    page = 1

    while True:
        variables = {"workspaceId": workspace_id}
        if after:
            variables["after"] = after

        data = graphql_request(token, QUERY_ISSUES, variables)
        workspace = data.get("workspace")

        if workspace is None:
            print(
                f"Error: Workspace '{workspace_id}' not found or not accessible.\n"
                "Tip: Run --list-workspaces to see available workspace IDs.",
                file=sys.stderr,
            )
            sys.exit(1)

        connection = workspace.get("issues", {})
        page_nodes = connection.get("nodes", [])
        page_info = connection.get("pageInfo", {})

        actual = [n for n in page_nodes if not n.get("pullRequest")]
        issues.extend(actual)
        skipped = len(page_nodes) - len(actual)
        skip_msg = f", skipped {skipped} PR(s)" if skipped else ""
        print(
            f"  Page {page}: fetched {len(actual)} issues (total so far: {len(issues)}{skip_msg})"
        )

        if not page_info.get("hasNextPage"):
            break

        after = page_info.get("endCursor")
        page += 1

    return issues


def issue_to_row(issue: dict) -> dict:
    """Map a ZenHub issue node to a Jira CSV row dict."""
    pipeline_issue = issue.get("pipelineIssue") or {}
    pipeline = pipeline_issue.get("pipeline") or {}
    pipeline_name = pipeline.get("name", "")

    state = issue.get("state", "")
    if pipeline_name:
        status = pipeline_name
    elif state.upper() == "CLOSED":
        status = "Done"
    else:
        status = "Open"

    assignees_nodes = (issue.get("assignees") or {}).get("nodes", [])
    assignee = ",".join(a["login"] for a in assignees_nodes if a.get("login"))

    label_nodes = (issue.get("labels") or {}).get("nodes", [])
    labels = ",".join(l["name"] for l in label_nodes if l.get("name"))

    repo = issue.get("repository") or {}
    owner = repo.get("ownerName", "")
    repo_name = repo.get("name", "")
    repository = f"{owner}/{repo_name}" if owner and repo_name else repo_name or owner

    return {
        "Summary": issue.get("title", ""),
        "Description": issue.get("body", "") or "",
        "Status": status,
        "Assignee": assignee,
        "Issue Type": "Task",
        "Labels": labels,
        "Repository": repository,
        "External issue URL": issue.get("htmlUrl", ""),
    }


CSV_FIELDNAMES = [
    "Summary",
    "Description",
    "Status",
    "Assignee",
    "Issue Type",
    "Labels",
    "Repository",
    "External issue URL",
]


def export_csv(issues: list, output_path: str) -> None:
    """Write issue rows to a Jira-compatible CSV file."""
    rows = [issue_to_row(issue) for issue in issues]

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nExported {len(rows)} issues to: {output_path}")


def get_token(args) -> str:
    token = args.token or os.environ.get("ZENHUB_TOKEN", "")
    if not token:
        print(
            "Error: ZenHub API token is required.\n"
            "  Provide it via --token or set the ZENHUB_TOKEN environment variable.\n"
            "  Get a token at: https://app.zenhub.com/settings/tokens",
            file=sys.stderr,
        )
        sys.exit(1)
    return token


def main():
    parser = argparse.ArgumentParser(
        description="Export ZenHub workspace issues to a Jira-compatible CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Step 1: discover workspace IDs
  python zenhub_to_jira.py --token <TOKEN> --list-workspaces

  # Step 2: export issues to CSV
  python zenhub_to_jira.py --token <TOKEN> --workspace-id <ID>
  python zenhub_to_jira.py --workspace-id <ID> --output my_export.csv
        """,
    )

    parser.add_argument(
        "--token",
        metavar="TOKEN",
        help="ZenHub personal access token (or set ZENHUB_TOKEN env var)",
    )
    parser.add_argument(
        "--workspace-id",
        metavar="ID",
        default=os.environ.get("ZENHUB_WORKSPACE_ID", ""),
        help="ZenHub workspace ID to export (or set ZENHUB_WORKSPACE_ID env var)",
    )
    parser.add_argument(
        "--list-workspaces",
        action="store_true",
        help="List accessible workspaces and exit",
    )
    parser.add_argument(
        "--output",
        metavar="FILE",
        help="Output CSV file path (default: zenhub_export_<timestamp>.csv)",
    )

    args = parser.parse_args()

    token = get_token(args)

    if args.list_workspaces:
        list_workspaces(token)
        return

    if not args.workspace_id:
        parser.error(
            "Provide --workspace-id <ID> or set ZENHUB_WORKSPACE_ID.\n"
            "Run --list-workspaces to discover available workspace IDs."
        )

    output_path = (
        args.output
        or f"exports/zenhub_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    print(f"Fetching issues from workspace: {args.workspace_id}")
    issues = fetch_all_issues(token, args.workspace_id)
    print(f"\nTotal issues fetched: {len(issues)}")

    export_csv(issues, output_path)


if __name__ == "__main__":
    main()
