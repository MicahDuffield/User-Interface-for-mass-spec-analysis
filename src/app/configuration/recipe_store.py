"""Recipe-only extension of the output policy: revision-checked atomic replacement.

All writable streams still come from OutputArea's exclusive-create factory.
Existing recipes are never opened for writing. Replacement is restricted to a
previously read, valid application recipe with unchanged identity AND SHA-256.
Failed temporary artifacts are retained; source files are never changed.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from uuid import uuid4

from app.models import FigureRecipe
from app.utils.source_protection import OutputArea, OutputKind, SourceRegistry
from .recipe_codec import MAX_RECIPE_BYTES, RecipeError, decode_recipe, encode_recipe


@dataclass(frozen=True)
class RecipeRevision:
    """Optimistic concurrency token for one validated, read-only-opened recipe."""

    path: Path
    device: int
    inode: int
    size_bytes: int
    modified_ns: int
    sha256: str


@dataclass(frozen=True)
class RecipeDocument:
    """Validated settings and the exact application-file revision that contains them."""

    recipe: FigureRecipe
    revision: RecipeRevision


class RecipeStore:
    """Read strict recipes and save only new or explicitly loaded application files."""

    def __init__(self, registry: SourceRegistry) -> None:
        """Share source protections; construction has no filesystem effects."""
        self.registry = registry

    def _area(self, path: Path) -> OutputArea:
        if not path.is_absolute():
            raise RecipeError("Choose an absolute recipe path.")
        return OutputArea(path.parent, self.registry)

    def read(self, path: Path) -> RecipeDocument:
        """Read a regular non-linked JSON recipe, validating bytes and stable identity.

        Recipe files are not registered as experimental sources. A path already
        registered as a source is always refused, regardless of JSON contents.
        """
        with self.registry._lock:
            path = self._area(path).validate_recipe_path(path.name)
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise RecipeError("A recipe must be a regular file with no hard-link aliases.")
            if before.st_size > MAX_RECIPE_BYTES:
                raise RecipeError("Recipe exceeds the 1 MiB size limit.")
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if self._stamp(opened) != self._stamp(before):
                    raise RecipeError("Recipe changed while opening it. Load it again.")
                data = stream.read(MAX_RECIPE_BYTES + 1)
                after = os.fstat(stream.fileno())
            self._area(path).validate_recipe_path(path.name)
            if self._stamp(after) != self._stamp(before) or self._stamp(path.stat()) != self._stamp(before):
                raise RecipeError("Recipe changed while reading it. Load it again.")
            if len(data) != before.st_size:
                raise RecipeError("Recipe could not be read completely.")
            recipe = decode_recipe(data)
            revision = RecipeRevision(path, before.st_dev, before.st_ino, len(data), before.st_mtime_ns,
                                      hashlib.sha256(data).hexdigest())
            return RecipeDocument(recipe, revision)

    @staticmethod
    def _stamp(info: os.stat_result) -> tuple[int, int, int, int, int]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink

    def validate_new(self, path: Path, recipe: FigureRecipe) -> Path:
        """Preflight a new recipe without creating files or directories."""
        encode_recipe(recipe)
        return self._area(path).validate(path.name, OutputKind.RECIPE)

    def save_as(self, path: Path, recipe: FigureRecipe) -> RecipeDocument:
        """Create and sync one new recipe exclusively; never overwrite on Save As."""
        text = encode_recipe(recipe)
        with self.registry._lock:
            area = self._area(path)
            self.validate_new(path, recipe)
            with area.open_new_text(path.name, OutputKind.RECIPE) as output:
                output.write(text)
                output.sync()
            document = self.read(output.path)
            if document.revision.sha256 != hashlib.sha256(text.encode("utf-8")).hexdigest():
                raise RecipeError(f"New recipe failed verification; artifact retained: {output.path}")
            return document

    def save(self, expected: RecipeRevision, recipe: FigureRecipe) -> RecipeDocument:
        """Replace only the unchanged validated recipe represented by expected.

        Sync a new sibling, reread/validate both revisions, then os.replace it.
        This serializes source selection within this process, not malicious
        filesystem activity by other programs. Any failed sibling is retained.
        """
        if not isinstance(expected, RecipeRevision):
            raise RecipeError("Load or Save As a recipe before updating it.")
        text = encode_recipe(recipe)
        path = expected.path
        with self.registry._lock:
            if self.read(path).revision != expected:
                raise RecipeError("Recipe changed externally. Load it again or use Save As; nothing was replaced.")
            area = self._area(path)
            name = f".{path.stem}.pending-{uuid4().hex}.json"
            temporary: Path | None = None
            try:
                with area.open_new_text(name, OutputKind.RECIPE) as output:
                    temporary = output.path
                    output.write(text)
                    output.sync()
                candidate = self.read(temporary)
                if candidate.recipe != recipe or candidate.revision.sha256 != hashlib.sha256(text.encode("utf-8")).hexdigest():
                    raise RecipeError("Temporary recipe verification failed.")
                if self.read(path).revision != expected:
                    raise RecipeError("Recipe changed during Save. The existing file was not replaced.")
                # Both paths are exact validated application artifacts. Registry
                # locking prevents either from becoming a selected source here.
                self.registry.assert_not_source(temporary)
                self.registry.assert_not_source(path)
                os.replace(temporary, path)
            except Exception as error:
                retained = f"\nAny new temporary artifact is retained: {temporary}" if temporary else ""
                raise RecipeError(f"Recipe Save failed: {error}{retained}") from error
            revision = RecipeRevision(path, candidate.revision.device, candidate.revision.inode,
                                      candidate.revision.size_bytes, candidate.revision.modified_ns,
                                      candidate.revision.sha256)
            return RecipeDocument(recipe, revision)
