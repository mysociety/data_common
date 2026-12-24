# data_common

Tools to tidy up jupyter notebook use.
Includes default mysociety theme for altair charts and helper functions to render to markdown readmes.

To use the altair chart with support for our fonts + logo, use `Chart` rather than `alt.Chart`.

In cell code at top include:

```
from data_common.notebook import *

```

and if wanted to automatically render, add this cell code to bottom:

```
# make sure you save before running this
render_to_markdown()
render_to_html()
```

## Updating common dependencies

Dependencies for the shared package live in `pyproject.toml`. The base package is deliberately small; install the feature extras needed by the repository.

```bash
# The normal data-publication environment
uv sync --extra dataset

# Work on every data_common feature
uv sync --all-extras
```

The available extras are:

- `dataset` — the standard dataset build, validation and publication workflow
- `notebook` — lightweight notebook helpers
- `render` — notebook-to-Markdown/HTML/DOCX rendering
- `google` — Google Drive and Docs publication
- `charts` — Altair chart creation and rendering
- `analysis` — plotting, clustering and scientific-analysis helpers
- `geo` — GeoPandas and parquet helpers
- `db` — standalone DuckDB helpers
- `validation` — Pydantic URL helpers

The `dev` dependency group supplies Ruff, Pyright and type stubs. uv installs it by default.

## Dataset site extensions

Create a project-local page with shared templates and static publication:

```bash
dataset create-extension --module my_project.example --title "Example" --route example
```

The command writes `src/my_project/example.py` (without overwriting existing
files) and prints the configuration to add to `pyproject.toml`:

```toml
[tool.dataset.site]
extensions = ["my_project.example:create_extension"]
```

Use `--repo-root PATH` to scaffold in another repository. The module must be
importable in the site's environment. Add to an existing extensions list instead
of replacing it.

An extension factory accepts `SiteSettings` and returns
`data_common.dataset.site.extensions.SiteExtension`:

- `blueprint`: a Flask blueprint, registered under the site's `base_url` followed
  by its own `url_prefix`, if set. Namespace template names, e.g.
  `example/index.html`, and extend `base.html` for shared
  layout. `site_settings`, `site_path` and shared navigation are available.
- `targets`: a list of `BuildTarget(url, destination, mimetype="text/html")`.
  URLs include the base path; destinations are relative paths such as
  `example/index.html`. Set `mimetype=None` to skip response MIME validation.
  Declare every static state explicitly. Use path segments rather than query
  parameters for filters that must work on static hosting.
- `navigation`: optional `NavigationItem` entries shown in the header and the
  homepage Tools list; construct their URLs with
  `settings.site_path`.

Routes with the same path pattern and overlapping HTTP methods are rejected.
Parameter names do not distinguish patterns (`/<id>` and `/<name>` conflict).
Separate GET and POST handlers are allowed; OPTIONS is ignored for this check.
Different converters and static versus variable routes use Flask's normal
precedence; the check does not detect every possible overlapping pattern.

Blueprint static folders are automatically included in builds. Set a namespaced
`static_url_path`, e.g. `/example/assets`, and link with
`url_for("blueprint_name.static", filename="page.css")`. Core `assets/`, `data/`
and analysis `notebook_resources/` output directories are reserved, along with
the generated `.nojekyll` file. The builder rejects duplicate targets, unsafe
paths and file/directory collisions before cleaning existing output. Declared
pages and discovered assets appear in `dataset site routes` and pass through the
same response and link checks as core pages. Asset URLs remain URL-encoded while
output filenames and link checks use decoded paths. Discovered assets do not
modify the factory's target list.

No extensions are loaded unless explicitly configured. Factories run once per
app; they should read prepared local data rather than fetch remote data or write
files.

## Publishing worked queries

Add `custom.recipes` to `datapackage.yaml` to show how to answer specific
questions. Each query requires a nonblank `question` and `sql`. For example,
a dataset called `demo` might publish this DuckDB query.

```yaml
custom:
  recipes:
  - id: people-by-region
    question: How many registered people live in each region?
    dialect: duckdb
    views:
    - demo.people
    sql: |
      SELECT region, count(*) AS people
      FROM demo.people
      GROUP BY region
    result_grain: One row per recorded region, including a group for missing values.
    caveat: Counts include inactive registrations.
    minimum_rows: 1
```

Keep an optional `id` stable when rewording a question. It must be unique
within the package. Use `views` for qualified catalogue names, including
other packages a query depends on. Use `result_grain` to explain what one
row represents and `caveat` for interpretation limits. A nonnegative integer
`minimum_rows` gives a lower bound for a consumer's test. Zero allows an
empty result, which can be useful for queries that find data errors.

Access typed examples through `package.extras.recipes` or import
`QueryRecipe` from `data_common.dataset`. Publication preserves extra
properties and omits unspecified defaults. Recipe-only changes suggest a
patch release. Metadata validation does not run SQL or check view availability.
Test reviewed queries against the intended release before publication.

## Sharing column definitions

Put common defaults in `shared_fields.yaml` alongside the package directories
(usually `data/packages/shared_fields.yaml`). Both this file and package-level
defaults are optional. For example, two packages might use the same person IDs.

```yaml
shared_fields:
  person_id:
    type: string
    description: Stable identifier for a participant.
    custom:
      concept: example:participant-id
      identifier:
        scheme: example:person
        role: subject
```

In a package's `datapackage.yaml`, narrow the definition for that dataset.

```yaml
custom:
  shared_fields:
    person_id:
      description: Participant enrolled in the survey.
```

In a resource's `schema.fields`, an exact name inherits automatically. A
different name can refer to the same definition. Use `shared_field: false`
on a field to opt out if the name is coincidental.

```yaml
- name: person_id
  type: string
- name: comparison_id
  type: string
  shared_field: person_id
  description: Participant selected for comparison.
  custom:
    identifier:
      role: peer
```

The comparison field keeps its own column name and inherits the scheme and
concept. Mappings merge recursively in repository, package, resource order.
A local value replaces an earlier scalar or list. Remove existing local
descriptions to inherit wording. A null description left by inference also
inherits. A missing explicit reference or incompatible type fails resolution.
A shared type checks the local type without casting data. Shared definitions
support title, description, type, custom metadata and constraints such as
required or minimum. Keep examples, inferred unique and enum values, primary
keys and foreign keys local to their resources.

The build reads local files only. Schema regeneration keeps inherited defaults
out of the source resources. Validation, version comparison and publication use
the resolved fields. Stored versions contain their own resolved descriptors.
Changes to effective descriptions or annotations suggest a patch release.
Editing unused defaults has no effect on published schemas.

### Reviewing definitions with an agent

1. Read the local build, examples, schema and values. Consult the publisher's
   field and identifier guides where available. Match meaning across wording
   differences and check same-name columns for different meanings.
2. Compare what each row represents, units, periods, geography, missing values,
   denominators and identifier roles. Keep qualifications local. Flag unclear
   differences for review before merging definitions.
3. Move verified common metadata to the narrowest shared scope. Keep explicit
   aliases for different names and opt out of incidental matches. Use a
   publisher-approved `custom.concept` for discovery when available. Check
   `custom.identifier` and actual values separately before joining.
4. Compare the resolved descriptors before and after regeneration. Run
   `dataset validate --all` and the publisher's tests. Check that older
   versions still resolve identically. Report possible new catalogue concepts
   with representative fields, counterexamples and sources.

## Helping people choose and interpret tables

List the tasks a table supports in `custom.use_for`, even for a single task.
“Which table do I need?” groups tasks by table after the package downloads
and shows each table’s download formats once. The guide appears only when
at least one resource has a task.

```yaml
custom:
  use_for:
  - Find current and former councils and their codes
  - Check which councils replaced a former council
```

Give fields a short `title` alongside the exact column name. The data dictionary
shows the type, key constraints, description and example. Readers can expand
allowed values and identifier details. Explain meaningful blanks in the field
description. Query recipes remain available in package metadata.
