"""Trusted read scopes resolved from registered metadata, never from request paths."""
import os
import re
from dataclasses import dataclass
from pathlib import Path

from episode_logger import read_episode_identity, trajectory_run_id
from pursuit_history import read_trace_bindings
from trace_read import ReadFault, safe_child, stamp


@dataclass(frozen=True)
class TraceAccess:
    # None means the local body owner / authenticated launcher session.
    scopes: frozenset | None = frozenset()
    evidence: bool = False

    def allows(self, scope):
        return self.scopes is None or scope in self.scopes


class ScopeResolver:
    def __init__(self, root, system_db=None):
        self.root = Path(root).resolve()
        self.pulse = self.root / "data" / "world_pulse.db"
        self.supervision = self.root / "data" / "spill" / "supervision"
        self.system_db = Path(system_db) if system_db else (
            Path(os.environ.get("INDIEBIZ_USERDATA") or self.root / "data") / "system_ai_memory.db")

    def store_id(self, recorded):
        """Map an owner-recorded data address, never grant access to generation files.

        A retired generation's data view can disappear. Its exact supervision
        namespace still names the canonical store; arbitrary basename matches,
        traversals and symlinks below the canonical store remain forbidden.
        """
        from supervision_store import trace_directory
        path = Path(recorded)
        if '..' in path.parts:
            raise ReadFault('forbidden', 'access_denied')
        try:
            parts = path.relative_to(self.supervision).parts
            if len(parts) != 1:
                raise ValueError
        except ValueError:
            parts = path.relative_to(self.root / 'data/restart_control/generations').parts
            if (len(parts) != 5 or not re.fullmatch(r'[0-9a-f]{32}', parts[0])
                    or parts[1:4] != ('data', 'spill', 'supervision')):
                raise ReadFault('forbidden', 'access_denied')
        store_id = parts[-1]
        trace_directory(self.supervision, store_id)
        return store_id

    def validate_store(self, store_id, task_id):
        from supervision_store import read_trace_chart_owner, read_trace_events
        binding = read_trace_events(self.supervision, store_id, limit=1)
        if not binding['rows']:
            # 사건 파일은 7일 뒤 지워지고 길 기록(문제공간차트)만 남는다. 그때는 차트 손잡이가 적어 둔 일로
            # 이 저장소가 누구의 것인지 확인한다. 사건 파일이 있는 동안은 늘 사건 파일의 첫 줄이 기준이다.
            if binding['status'] == 'missing':
                owner = read_trace_chart_owner(self.supervision, store_id)
                if owner is not None:
                    if owner != task_id:
                        raise ReadFault('forbidden', 'supervision_task_mismatch')
                    return
            raise ReadFault(binding['status'] if binding['status'] != 'empty' else 'missing',
                            binding.get('reason') or 'store_identity_missing')
        if binding['rows'][0].get('_offset') != 0:
            raise ReadFault('partial', 'store_identity_missing')
        if binding['rows'][0].get('task_id') != task_id:
            raise ReadFault('forbidden', 'supervision_task_mismatch')

    def scopes(self, access):
        # Read the existing owner's metadata without ProjectManager's mkdir/init.
        import json
        registry = safe_child(self.root / "projects", "projects.json")
        if registry.stat().st_size > 256 * 1024:
            raise ReadFault("partial", "scope_registry_budget")
        projects = json.loads(registry.read_text(encoding="utf-8"))
        if not isinstance(projects, list) or len(projects) > 64:
            raise ReadFault("partial", "scope_registry_budget")
        scopes = {"system": self.system_db} if access.allows("system") else {}
        for project in projects:
            if not isinstance(project, dict):
                raise ReadFault("malformed", "invalid_scope_registry")
            if project.get("type") != "project":
                continue
            key = project.get("id")
            if not key or not access.allows(key):
                continue
            # Registered path is authority, but its resolved location must stay in projects.
            registered = Path(project.get("path") or self.root / "projects" / key)
            try:
                parts = registered.relative_to(self.root / "projects").parts
            except ValueError:
                continue
            scopes[key] = safe_child(self.root / "projects", *parts, "conversations.db")
        return scopes

    def resolve(self, access, *, episode_id=None, task_id=None, run_id=None,
                project=None, owner=None):
        if access.scopes == frozenset() or (project is not None and not access.allows(project)):
            raise ReadFault("forbidden", "access_denied")
        if episode_id is None and (not project or not owner or not (task_id or run_id)):
            raise ReadFault("forbidden", "validated_scope_required")
        catalog = self.scopes(access)
        if project is not None and project not in catalog:
            raise ReadFault("forbidden", "access_denied")
        episode = read_episode_identity(self.pulse, episode_id=episode_id, task_id=task_id, run_id=run_id)
        if episode["status"] not in {"ok", "empty"}:
            raise ReadFault(episode["status"], episode["reason"])
        episodes = episode["rows"]
        if episode_id is not None and not episodes:
            raise ReadFault("missing", "episode_missing")
        tasks = {r["task_id"] for r in episodes if r.get("task_id")}
        if task_id:
            tasks.add(task_id)
        if len(tasks) > 1:
            raise ReadFault("partial", "ambiguous_task_identity")
        if not tasks and episode_id is None:
            raise ReadFault("missing", "task_identity_missing")
        task = next(iter(tasks), "")
        candidates, diagnostics, failed_scopes = [], [], []
        for scope, path in catalog.items():
            if project is not None and scope != project:
                continue
            from execution_identity import read_bindings
            identity_rows = read_bindings(path, episode_id=episode_id, task_id=task, owner=owner)
            binding = read_trace_bindings(path, episode_id=episode_id, task_id=task, owner=owner)
            if identity_rows["status"] not in {"ok", "empty", "missing"}:
                failed_scopes.append(scope)
            for row in identity_rows["rows"]:
                if row["task_id"] == task:
                    candidates.append({**row, "project": scope})
            if binding["status"] not in {"ok", "empty", "missing"}:
                failed_scopes.append(scope)
            for row in binding["rows"]:
                if row["task_id"] == task:
                    candidates.append({**row, "project": scope})
        owners = {(r["project"], r["agent_key"]) for r in candidates}
        selected = None
        if len(owners) == 1 and not failed_scopes:
            selected = next(iter(owners))
        elif len(owners) > 1:
            diagnostics.append("ambiguous_scope_identity")
        else:
            diagnostics.append("scope_identity_missing" if not failed_scopes else "scope_lookup_incomplete")
        # Episode joins require recorded ownership; never infer it from the requested owner.
        if episode_id is None:
            if selected is None:
                raise ReadFault("partial", diagnostics[0])
            ids = {str(r["episode_id"]) for r in candidates if r["episode_id"]}
            episodes = [r for r in episodes if str(r["id"]) in ids]
        elif access.scopes is not None and (selected is None or selected[0] not in access.scopes):
            raise ReadFault("forbidden", "access_denied")
        # A user-supplied mismatched scope never silently falls back to the global episode.
        if project is not None and (selected is None or selected != (project, owner)):
            raise ReadFault("forbidden", "access_denied")
        if not episodes:
            diagnostics.append("scoped_episode_missing")
        runs = {r.get("run_id") for r in episodes if r.get("run_id")}
        if run_id and runs and run_id not in runs:
            raise ReadFault("partial", "ambiguous_run_identity")
        run = next(iter(runs)) if len(runs) == 1 else trajectory_run_id(task) if not runs and task else None
        identity = {"task_id": task, "run_id": run, "episode_ids": [r["id"] for r in episodes],
                    "project": selected[0] if selected else None, "owner": selected[1] if selected and candidates else None,
                    "owner_relationship": "explicit" if selected and candidates else "missing",
                    "relationship": "ambiguous" if len(runs) > 1 else "explicit" if runs else "deterministic_legacy" if task else "missing",
                    "scope_relationship": "explicit" if selected else "ambiguous" if len(owners) > 1 else "missing"}
        return {"identity": identity, "episodes": episodes, "bindings": [r for r in candidates if r.get("pursuit_id")] if selected else [],
                "db": catalog[selected[0]] if selected else None, "diagnostics": diagnostics,
                "scope_status": "unavailable" if failed_scopes else "ok" if selected else "missing"}


def observe_runtime(episode_ids):
    """Only this process's explicit live episode registry is evidence. Absence is unknown."""
    from episode_logger import live_episode_ids
    active = sorted(set(episode_ids) & set(live_episode_ids()))
    return {"status": "running" if active else "unknown", "episode_ids": active,
            "basis": "local_live_episode_registry", "observed_at": stamp()}
