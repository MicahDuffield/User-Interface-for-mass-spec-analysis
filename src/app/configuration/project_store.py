"""Project-only, revision-checked replacement; all experimental files stay read-only."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import uuid4

from app.models.project_session import ProjectSession
from app.utils.source_protection import OutputKind
from .recipe_codec import RecipeError
from .recipe_store import RecipeRevision
from .settings_store import SettingsDocument, SettingsStore

MAX_PROJECT_BYTES = 32 * 1024 * 1024


class ProjectStore(SettingsStore):
    """Store bounded projects, replacing only the exact validated project revision."""

    def _byte_limit(self) -> int:
        return MAX_PROJECT_BYTES

    def save(self, expected: RecipeRevision, project: ProjectSession) -> SettingsDocument:
        """Verify a new sibling and atomically replace an unchanged application project.

        Source selection is locked throughout. All writes use exclusive creation;
        neither the original project nor experimental inputs are opened for writing.
        Failed new artifacts are retained, as in the existing recipe Save policy.
        """
        if not isinstance(expected, RecipeRevision) or not isinstance(project, ProjectSession):
            raise RecipeError('Load or Save As a project before updating it.')
        value = project.to_dict()
        text = self.encode(value)
        path = expected.path
        with self.registry._lock:
            current = self.read(path)
            ProjectSession.from_dict(current.value)
            if current.revision != expected:
                raise RecipeError('Project changed externally. Reload it or use Save Project As; nothing was replaced.')
            area = self._area(path)
            temporary: Path | None = None
            try:
                with area.open_new_text(f'.{path.stem}.pending-{uuid4().hex}.json', OutputKind.RECIPE) as output:
                    temporary = output.path
                    output.write(text)
                    output.sync()
                candidate = self.read(temporary)
                ProjectSession.from_dict(candidate.value)
                if candidate.value != value or candidate.revision.sha256 != hashlib.sha256(text.encode('utf-8')).hexdigest():
                    raise RecipeError('New project verification failed.')
                if self.read(path).revision != expected:
                    raise RecipeError('Project changed during Save; the existing file was not replaced.')
                self.registry.assert_not_source(temporary)
                self.registry.assert_not_source(path)
                os.replace(temporary, path)
            except Exception as error:
                retained = f'\nAny new temporary artifact is retained: {temporary}' if temporary else ''
                raise RecipeError(f'Project Save failed: {error}{retained}') from error
            revision = RecipeRevision(path, candidate.revision.device, candidate.revision.inode,
                                      candidate.revision.size_bytes, candidate.revision.modified_ns,
                                      candidate.revision.sha256)
            return SettingsDocument(value, revision)
