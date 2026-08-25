import base64
import os
import requests


API = "https://api.github.com"


class GitHubClient:

    def __init__(self):
        self.token = os.environ["GITHUB_TOKEN"]
        self.owner = os.environ["GITHUB_OWNER"]
        self.repo = os.environ["GITHUB_REPO"]

        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2026-03-10"
        }

    def request(self, method, path, **kwargs):
        response = requests.request(
            method,
            f"{API}{path}",
            headers=self.headers,
            timeout=30,
            **kwargs
        )

        if not response.ok:
            raise RuntimeError(
                f"GitHub API failed: {response.status_code} "
                f"{response.text[:1000]}"
            )

        return response.json() if response.text else {}

    def repository(self):
        return self.request(
            "GET",
            f"/repos/{self.owner}/{self.repo}"
        )

    def get_branch_sha(self, branch):
        data = self.request(
            "GET",
            f"/repos/{self.owner}/{self.repo}/git/ref/heads/{branch}"
        )

        return data["object"]["sha"]

    def get_commit(self, sha):
        return self.request(
            "GET",
            f"/repos/{self.owner}/{self.repo}/git/commits/{sha}"
        )

    def get_file(self, path, ref):
        data = self.request(
            "GET",
            f"/repos/{self.owner}/{self.repo}/contents/{path}",
            params={"ref": ref}
        )

        if isinstance(data, list):
            raise RuntimeError(f"{path} is a directory")

        content = base64.b64decode(data["content"]).decode("utf-8")

        return {
            "path": path,
            "sha": data["sha"],
            "content": content
        }

    def create_blob(self, content):
        return self.request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/git/blobs",
            json={
                "content": base64.b64encode(
                    content.encode("utf-8")
                ).decode("ascii"),
                "encoding": "base64"
            }
        )["sha"]

    def create_branch_commit(
        self,
        base_branch,
        branch,
        changes,
        deletions
    ):
        base_sha = self.get_branch_sha(base_branch)

        base_commit = self.get_commit(base_sha)
        base_tree = base_commit["tree"]["sha"]

        tree = []

        for change in changes:
            blob_sha = self.create_blob(change["content"])

            tree.append({
                "path": change["path"],
                "mode": "100644",
                "type": "blob",
                "sha": blob_sha
            })

        for path in deletions:
            tree.append({
                "path": path,
                "mode": "100644",
                "type": "blob",
                "sha": None
            })

        tree_response = self.request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/git/trees",
            json={
                "base_tree": base_tree,
                "tree": tree
            }
        )

        commit = self.request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/git/commits",
            json={
                "message": "SentinelAI: automated remediation",
                "tree": tree_response["sha"],
                "parents": [base_sha]
            }
        )

        self.request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/git/refs",
            json={
                "ref": f"refs/heads/{branch}",
                "sha": commit["sha"]
            }
        )

        return commit["sha"]

    def create_pr(self, head, base, title, body):
        return self.request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/pulls",
            json={
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": False,
                "maintainer_can_modify": False
            }
        )
