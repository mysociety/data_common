# Make a dataset easier to use for people and agents

Work in the dataset repository that uses `data_common`. Improve its source
metadata, add tests and verify the generated output. Use the packages named
in the request, or inspect the repository to identify the maintained packages.
Adapt the examples below to the actual data. Leave publication and version
bumps to the repository’s normal release process.

## 1. Find out what people can answer

Read the repository instructions, README, build code, tests, package and
resource YAML, and a sample of the data. Check which revision of
`data_common` the project actually runs. Its [metadata documentation](../README.md#sharing-column-definitions)
describes the supported keys. If a feature needs a dependency update, identify
that separately and continue with the parts the installed version supports.

For each table, write down what one row represents, the population and period
it covers, and how it relates to other tables. Check those claims against the
data. Look for overlapping releases, repeated observations, changing codes
and missing values. Save a baseline of the resolved schemas and row counts.

Pick real questions from the project’s purpose, examples or issue reports.
Include a common task and, where relevant, a question that looks easy but
could lead to a wrong answer. For example, counting visits by site is different
from counting distinct visitors. Trace each question to the tables, columns,
filters and assumptions needed to answer it.

## 2. Help readers choose a table

- Start each package description with what the dataset contains and who or
  what it covers. Then explain its uses. Put detailed join warnings where
  the reader needs them, in table or field descriptions and recipe caveats.
- Give each resource a short title and describe one row in plain language.
  Add `custom.use_for` to its `*.resource.yaml` for tasks it supports.
  Use an ordered list of short phrases, even for one task. Omit it when
  there is no useful guidance. Preserve other keys under `custom`.
- Put the main table before supporting lookups where that helps readers.
  Check the actual output order. The publisher honours resource
  `custom.dataset_order` and gives an existing `_sheet_order` precedence.
  This also changes worksheet order in Excel. Check the workbook and run
  `dataset version auto --auto-ban major --all --dry-run` before release.
- Give columns readable titles and keep their exact names. Explain units,
  denominators, dates, codes and what a blank usually means. Distinguish
  unknown values from zero and inapplicable values where the data allows.

Example for a fictional visits table with one row per recorded visit.

```yaml
custom:
  use_for:
  - Count recorded visits by site
  - Find the busiest day at each site
```

## 3. Share definitions and check relationships

Compare fields by meaning across tables, including ones with different
names or wording. Check units, time periods, geography, missing values and
identifier roles. Two columns called `site_id` might identify the site
visited and the site that referred the visitor.

- Put verified common defaults in `custom.shared_fields` in a package’s
  `datapackage.yaml`. For definitions shared across packages, use
  `shared_fields` in `shared_fields.yaml` beside the package directories.
  Keep one-off definitions local.
- Exact names inherit automatically. Use `shared_field: site_id` on a
  differently named field or `shared_field: false` for an accidental match.
  Remove redundant local descriptions so defaults apply. Keep genuine
  overrides, examples, inferred constraints and keys in the resource.
  Check every package affected by a repository-wide default.
- Consult the publisher’s vocabulary and identifier guide where available.
  Reuse verified `custom.concept` and `custom.identifier` values. Check the
  scheme and role separately. For a list of identifiers, verify `multiple`
  and `separator`. Record proposed concepts with evidence for review.
- Check for nulls and duplicates before declaring `schema.primaryKey`.
  Test composite keys as a group. For `schema.foreignKeys`, verify the
  target key, count unmatched values and compare row counts before and
  after joining. A shared concept alone cannot establish a safe join.

If a proposed key fails, show a concrete example and explain the effect on
the question. Preserve the data and flag the decision for review. Keep any
authorised data correction separate from the metadata change and test it.

## 4. Give agents tested questions

Add useful, answerable questions to `custom.recipes` in `datapackage.yaml`.
Preserve existing recipe IDs. Use the actual qualified portal view names.
Only `question` and `sql` are required. Include the other fields when known
so a consumer can discover, interpret and test the query.

```yaml
custom:
  recipes:
  - id: visits-by-site
    question: How many visits were recorded at each site?
    dialect: duckdb
    views:
    - example.visits
    sql: |
      SELECT site_id, count(*) AS visits
      FROM example.visits
      GROUP BY site_id
      ORDER BY site_id
    result_grain: One row per site code, with a separate group for missing codes.
    caveat: Repeat visits by the same person count separately.
    minimum_rows: 1
```

For this example, two visits to site A by the same person must count as two.
A visit with a missing code must stay in the result. Choose similarly
specific checks for the real questions. If a question needs information
the dataset lacks, explain what can be established and what else is needed.

## 5. Verify the migration

1. Use the repository’s test environment. Run `dataset validate --all`
   and the project’s normal tests. Distinguish pre-existing failures from
   regressions. Add focused tests for the behaviour introduced here.
2. Build in a temporary copy with the project configuration and shared
   definitions. Confirm the output path is inside that copy. Exercise
   `rebuild_all_resources(force_schema=True)`, `build_json()`,
   `copy_resources()` and `check_build_integrity()` on each `DataPackage`.
   Keep stored versions and published downloads untouched.
3. Compare resolved descriptors with the baseline. Check intended changes,
   inherited titles, local overrides, keys, task lists and recipes. Verify
   that inheritance directives stay out of the published schema and that
   data values and row counts are unchanged for a metadata-only migration.
4. Load the generated Parquet files as qualified DuckDB views. Review SQL
   before running it on isolated, read-only inputs. Check each recipe’s
   dependencies, result grain, expected values and any minimum row count.
   Metadata validation alone does not execute queries.
5. Preview the generated page. Check that “Which table do I need?” follows
   package downloads when present, groups tasks once per table and links
   to the correct tables and files. Check the dictionary on a narrow screen.
   Keep worked SQL in metadata. Verify that the site import preserves it.

Finish with a short summary of changes, representative questions and test
results. List unresolved data issues with examples and ask for feedback on
the decisions they affect. Separate portal or shared-library suggestions
from changes made in this dataset.
