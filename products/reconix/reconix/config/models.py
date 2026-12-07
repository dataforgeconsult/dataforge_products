"""Reconciliation configuration model (the contract for YAML/JSON recon definitions).

A recon definition is made of:
  * variables      - templated values (dates, concatenations, formatted strings) usable everywhere
  * datasets       - data reads from any source (JDBC, files, tables, temp views, Kafka, any Spark
                     format, custom plugins), with transforms, derived columns, column formatting,
                     partitioning, persistence and temp-view registration
  * legs           - one or more reconciliations between two datasets / views, each with forward,
                     backward or two-way matching, tolerances and duplicate handling
  * sinks          - where exceptions / matched / metrics are written (any environment)
  * notifications  - email recipients
  * alerts         - thresholds and anomaly detection
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# --------------------------------------------------------------------------- variables
class VariableSpec(StrictModel):
    """A variable may be a plain template string or a spec with type + format."""

    value: Any = Field(..., description="Template expression or literal, e.g. \"{{ today() | date_add(-1) }}\"")
    type: Literal["string", "date", "datetime", "int", "float", "bool", "list"] = "string"
    format: Optional[str] = Field(None, description="Output format for date/datetime (Java or strftime style)")
    input_format: Optional[str] = Field(None, description="Parse format when the value is a date string")
    description: Optional[str] = None


VariableValue = Union[str, int, float, bool, list, VariableSpec]


# --------------------------------------------------------------------------- sources
class ConnectorType(str, Enum):
    jdbc = "jdbc"
    file = "file"
    table = "table"
    tempview = "tempview"  # spark.sql over registered temp views (same run)
    sql = "sql"  # alias of tempview
    kafka = "kafka"
    spark_format = "spark_format"  # ANY spark datasource: mongodb, cassandra, snowflake, bigquery, delta, es ...
    http = "http"  # small REST/JSON sources, fetched on driver
    custom = "custom"  # python plugin "package.module:function"
    # object storage (files) - use with a saved `connection`
    s3 = "s3"
    storagegrid = "storagegrid"
    minio = "minio"
    azure = "azure"
    gcs = "gcs"
    hdfs = "hdfs"
    mongodb = "mongodb"
    bank_statement = "bank_statement"  # PDF / Word / CSV / Excel / MT940 / CAMT.053 / OFX statements, parsed into rows


OBJECT_STORE_CONNECTORS = {"s3", "storagegrid", "minio", "azure", "gcs", "hdfs"}


class JdbcPartitioning(StrictModel):
    column: Optional[str] = Field(None, description="Numeric/date column for parallel reads")
    lower_bound: Optional[Union[int, str]] = None
    upper_bound: Optional[Union[int, str]] = None
    num_partitions: int = 8
    auto_bounds: bool = Field(True, description="Query MIN/MAX of the column when bounds are not given")
    predicates: Optional[list[str]] = Field(None, description="Explicit WHERE predicates, one per partition")


class RepartitionSpec(StrictModel):
    num: Optional[int] = None
    columns: list[str] = Field(default_factory=list)
    coalesce: Optional[int] = None


class ColumnFormat(StrictModel):
    """Column level formatting applied after read (date formatting, trimming, casing, casting, padding)."""

    column: str
    type: Optional[Literal["string", "date", "timestamp", "decimal", "int", "long", "double", "boolean"]] = None
    input_format: Optional[str] = Field(None, description="Spark datetime pattern of the source value, e.g. dd/MM/yyyy")
    output_format: Optional[str] = Field(None, description="Render date/timestamp to string with this pattern")
    precision: int = 38
    scale: int = 2
    trim: bool = False
    upper: bool = False
    lower: bool = False
    lpad: Optional[int] = None
    pad_char: str = "0"
    regex_replace: Optional[list[str]] = Field(None, description="[pattern, replacement]")
    default: Optional[Any] = None
    rename_to: Optional[str] = None


class StatementOptions(StrictModel):
    """How to read a bank statement and which of its lines to keep (filters apply while reading)."""

    format: Literal["auto", "pdf", "docx", "csv", "xlsx", "mt940", "camt053", "ofx"] = "auto"
    account: Optional[str] = Field(None, description="Account number to stamp on every row when the file does not say")
    currency: Optional[str] = None
    date_formats: list[str] = Field(default_factory=list,
                                    description="Extra date patterns, Python strptime style, e.g. '%d-%b-%y'")
    day_first: bool = Field(True, description="Read 03/04/2026 as 3 April (True) or March 4 (False)")
    password: Optional[str] = Field(None, description="Password for protected PDFs (templated, e.g. from a variable)")
    pages: Optional[str] = Field(None, description="PDF pages to read, e.g. '1-3,5'")
    sheet: Optional[str] = Field(None, description="Excel sheet name (default: first)")
    line_pattern: Optional[str] = Field(
        None, description="Regex with named groups (date, description, amount, debit, credit, balance, reference, "
                          "value_date) for layouts the automatic reader does not understand")
    skip_patterns: list[str] = Field(default_factory=list, description="Regexes; matching lines are ignored")
    # ---- filters applied while reading
    date_from: Optional[str] = Field(None, description="Keep transactions on/after this date (YYYY-MM-DD, templated)")
    date_to: Optional[str] = None
    direction: Literal["both", "credit", "debit"] = "both"
    min_amount: Optional[float] = Field(None, description="Absolute amount floor")
    max_amount: Optional[float] = None
    include: list[str] = Field(default_factory=list, description="Keep only lines whose description contains any of these "
                                                                  "(case-insensitive); prefix with 're:' for a regex")
    exclude: list[str] = Field(default_factory=list, description="Drop lines whose description contains any of these")
    search: Optional[str] = Field(None, description="Fuzzy search: keep lines whose description resembles this text")
    search_threshold: float = Field(0.7, ge=0, le=1)


class DatasetConfig(StrictModel):
    name: str
    connector: ConnectorType
    description: Optional[str] = None
    connection: Optional[str] = Field(None, description="Saved connection name (credentials/endpoints are injected at run time)")
    database: Optional[str] = Field(None, description="Database override for the connection (JDBC / MongoDB)")
    bucket: Optional[str] = Field(None, description="Bucket / container for object-store connectors (default from connection)")
    topic: Optional[str] = Field(None, description="Kafka topic")
    options: dict[str, Any] = Field(default_factory=dict, description="Connector options (templated)")
    query: Optional[str] = Field(None, description="SQL for jdbc / table / tempview connectors (templated)")
    table: Optional[str] = None
    path: Optional[Union[str, list[str]]] = None
    format: Optional[str] = Field(None, description="File / spark datasource format")
    schema_ddl: Optional[str] = Field(None, alias="schema", description="Optional DDL schema, e.g. 'id INT, amt DECIMAL(18,2)'")
    plugin: Optional[str] = Field(None, description="custom connector: 'module.path:function'")
    statement: Optional[StatementOptions] = Field(None, description="bank_statement connector: reading options and filters")
    partitioning: Optional[JdbcPartitioning] = None
    select: Optional[list[str]] = Field(None, description="Spark SQL expressions to select")
    filter: Optional[str] = Field(None, description="Spark SQL predicate (templated)")
    derived_columns: dict[str, str] = Field(default_factory=dict, description="name -> Spark SQL expression, e.g. concat_ws('-', a, b)")
    column_formats: list[ColumnFormat] = Field(default_factory=list)
    transforms: list[str] = Field(default_factory=list, description="Sequential SQL; use {{ this }} for the current view")
    repartition: Optional[RepartitionSpec] = None
    persist: Optional[str] = Field("MEMORY_AND_DISK", description="Storage level or null to disable")
    tempview: Optional[str] = Field(None, description="Temp view name to register (defaults to dataset name)")
    checkpoint: Optional[bool] = Field(None, description="Write to checkpoint storage for resume (default from recon)")
    count_rows: bool = True
    depends_on: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"invalid dataset name '{v}' (letters, digits, underscore)")
        return v

    @model_validator(mode="after")
    def _check(self) -> "DatasetConfig":
        c = self.connector
        if c == ConnectorType.jdbc and not (self.query or self.table or self.options.get("dbtable")):
            raise ValueError(f"dataset '{self.name}': jdbc needs query or table")
        if c == ConnectorType.jdbc and not (self.connection or self.options.get("url")):
            raise ValueError(f"dataset '{self.name}': jdbc needs a connection (or options.url)")
        if c.value in OBJECT_STORE_CONNECTORS:
            if not self.connection:
                raise ValueError(f"dataset '{self.name}': {c.value} needs a connection")
            if not (self.path and self.format):
                raise ValueError(f"dataset '{self.name}': {c.value} needs path and format")
        if c == ConnectorType.mongodb and not (self.connection and self.table):
            raise ValueError(f"dataset '{self.name}': mongodb needs a connection and table (collection)")
        if c == ConnectorType.kafka and not (self.connection or self.options.get("kafka.bootstrap.servers")):
            raise ValueError(f"dataset '{self.name}': kafka needs a connection (or options kafka.bootstrap.servers)")
        if c == ConnectorType.file and not (self.path and self.format):
            raise ValueError(f"dataset '{self.name}': file needs path and format")
        if c in (ConnectorType.tempview, ConnectorType.sql) and not self.query:
            raise ValueError(f"dataset '{self.name}': tempview needs query")
        if c == ConnectorType.table and not (self.table or self.query):
            raise ValueError(f"dataset '{self.name}': table needs table or query")
        if c == ConnectorType.spark_format and not self.format:
            raise ValueError(f"dataset '{self.name}': spark_format needs format")
        if c == ConnectorType.custom and not self.plugin:
            raise ValueError(f"dataset '{self.name}': custom needs plugin")
        if c == ConnectorType.http and not (self.options.get("url") or self.connection):
            raise ValueError(f"dataset '{self.name}': http needs options.url")
        if c == ConnectorType.bank_statement and not self.path:
            raise ValueError(f"dataset '{self.name}': bank_statement needs path (a file, folder or list of files)")
        return self

    @property
    def view_name(self) -> str:
        return self.tempview or self.name


# --------------------------------------------------------------------------- sinks
class SinkType(str, Enum):
    jdbc = "jdbc"
    file = "file"
    table = "table"
    kafka = "kafka"
    tempview = "tempview"
    console = "console"
    spark_format = "spark_format"
    custom = "custom"
    s3 = "s3"
    storagegrid = "storagegrid"
    minio = "minio"
    azure = "azure"
    gcs = "gcs"
    hdfs = "hdfs"
    mongodb = "mongodb"


class SinkConfig(StrictModel):
    connector: SinkType
    connection: Optional[str] = Field(None, description="Saved connection name")
    database: Optional[str] = None
    bucket: Optional[str] = None
    options: dict[str, Any] = Field(default_factory=dict)
    path: Optional[str] = Field(None, description="For file sinks; templated, e.g. s3a://bkt/exc/{{ recon_id }}/{{ run_date }}")
    format: Optional[str] = "parquet"
    table: Optional[str] = None
    mode: Literal["append", "overwrite", "ignore", "error"] = "append"
    partition_by: list[str] = Field(default_factory=list)
    coalesce: Optional[int] = None
    columns: Optional[list[str]] = Field(None, description="Subset / ordering of output columns")
    pre_actions: list[str] = Field(default_factory=list, description="SQL executed on JDBC target before write (idempotency)")
    post_actions: list[str] = Field(default_factory=list)
    tempview: Optional[str] = None
    plugin: Optional[str] = None
    topic: Optional[str] = None


class OutputConfig(StrictModel):
    exceptions: Optional[SinkConfig] = Field(None, description="All exceptions (status column distinguishes types)")
    forward_unmatched: Optional[SinkConfig] = None
    backward_unmatched: Optional[SinkConfig] = None
    mismatched: Optional[SinkConfig] = None
    duplicates: Optional[SinkConfig] = None
    matched: Optional[SinkConfig] = None
    consolidated: Optional[SinkConfig] = Field(
        None, description="Legs with additional sources: one row per anchor record with its status in every source")
    consolidated_exceptions: Optional[SinkConfig] = Field(
        None, description="Legs with additional sources: anchor records not matched in every required source")
    column_mode: Literal["all", "compact"] = Field("all", description="all = every left_/right_ column; compact = keys + compared fields")
    columns: Optional[list[str]] = Field(
        None,
        description="Columns to show in exception/matched outputs, in order. Each entry is a column name or Spark SQL "
                    "expression over the output columns (key_<k>, left_<col>, right_<col>, mismatch_fields, "
                    "match_rule, exception_type ...), e.g. 'left_amount AS switch_amount', "
                    "'right_txn_amount - left_amount AS difference'.",
    )
    include_meta: bool = Field(True, description="Prepend recon_id, run_id, leg, business_date, exception_type, recon_ts")
    include_record_json: bool = False


# --------------------------------------------------------------------------- legs
class KeyMapping(StrictModel):
    left: str
    right: str
    trim: bool = True
    case_insensitive: bool = False
    cast: Optional[str] = Field(None, description="Cast both sides, e.g. string, bigint")
    left_expr: Optional[str] = Field(None, description="Spark SQL expression over left columns instead of plain column")
    right_expr: Optional[str] = None


class MatchRule(StrictModel):
    """A matching pass. Keys inside a rule are AND-ed; rules are OR-ed (waterfall over still-unmatched records)."""

    name: str
    keys: list[KeyMapping] = Field(default_factory=list)
    condition: Optional[str] = Field(
        None, description="Extra Spark SQL predicate using l.<col> / r.<col>, e.g. 'abs(l.amount - r.amt) <= 0.01 "
                          "AND abs(datediff(l.txn_date, r.value_date)) <= 1'. May use fuzzy_score(l.a, r.b) for fuzzy "
                          "matching on text.")
    best_match: bool = Field(
        False, description="When several candidates qualify, pair each record with its best one (highest score) "
                           "instead of skipping ambiguous records")
    score: Optional[str] = Field(
        None, description="Expression ranking candidates for best_match, e.g. 'fuzzy_score(l.narration, r.description)'. "
                          "Default: the fuzzy_score terms found in the condition, else the first candidate")

    @model_validator(mode="after")
    def _needs_something(self) -> "MatchRule":
        if not self.keys and not self.condition:
            raise ValueError(f"match rule '{self.name}' needs keys or a condition")
        return self

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"invalid match rule name '{v}'")
        return v


class CompareField(StrictModel):
    left: str
    right: str
    name: Optional[str] = None
    type: Literal["string", "numeric", "date", "timestamp", "boolean", "fuzzy"] = "string"
    tolerance: float = 0.0
    tolerance_pct: float = 0.0
    trim: bool = True
    case_insensitive: bool = False
    null_equals_null: bool = True
    left_format: Optional[str] = Field(None, description="Date pattern to parse left string values")
    right_format: Optional[str] = None
    time_tolerance_seconds: int = 0
    fuzzy_method: Literal["token_set", "levenshtein", "jaro_winkler", "partial"] = Field(
        "token_set", description="fuzzy: how text similarity is measured")
    fuzzy_threshold: float = Field(0.85, ge=0, le=1, description="fuzzy: similarity (0..1) at or above which values agree")

    @property
    def label(self) -> str:
        return self.name or (self.left if self.left == self.right else f"{self.left}~{self.right}")


class LegSource(StrictModel):
    """An extra source compared with the leg's left (anchor) source, beside the leg's right source."""

    name: str = Field(..., description="Short name, used in status columns and view names")
    dataset: str = Field(..., description="Dataset or temp view name")
    keys: list[KeyMapping] = Field(..., description="left = anchor column, right = this source's column")
    join_condition: Optional[str] = None
    match_rules: list[MatchRule] = Field(default_factory=list)
    compare: list[CompareField] = Field(default_factory=list)
    compare_logic: Optional[str] = None
    direction: Literal["forward", "backward", "both"] = "both"
    filter: Optional[str] = Field(None, description="Spark SQL predicate on this source")
    anchor_filter: Optional[str] = Field(
        None, description="Spark SQL predicate on the anchor: only these anchor records are expected in this source; "
                          "the others show NOT_APPLICABLE for it")
    amount: Optional[str] = Field(None, description="Amount column for value metrics")
    required: bool = Field(True, description="An anchor record counts as fully matched only if it matched here too")

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"invalid source name '{v}'")
        return v


class LegConfig(StrictModel):
    name: str
    description: Optional[str] = None
    left: str = Field(..., description="Dataset name or temp view name (including views from earlier legs)")
    right: str
    right_name: Optional[str] = Field(None, description="Short name of the right source in consolidated output "
                                                       "(default: the right dataset name)")
    additional_sources: list[LegSource] = Field(
        default_factory=list,
        description="More sources compared with the same left (anchor) records. Each is matched like the right source; "
                    "a consolidated result shows, per anchor record, its status in every source.")
    keys: list[KeyMapping]
    join_condition: Optional[str] = Field(
        None, description="Extra predicate AND-ed with the primary keys, using l.<col> / r.<col> (any logical operators)")
    match_rules: list[MatchRule] = Field(
        default_factory=list,
        description="Fallback matching passes (OR): records not matched by the primary keys are tried against each rule "
                    "in order. A pair is accepted only if it is unique on both sides within the pass.")
    compare: list[CompareField] = Field(default_factory=list)
    compare_logic: Optional[str] = Field(
        None, description="Boolean expression over compare field names deciding MATCHED vs MISMATCHED, "
                          "e.g. 'amount AND (txn_date OR value_date) AND NOT narration'. Default: all fields AND-ed.")
    direction: Literal["forward", "backward", "both"] = Field(
        "both", description="forward: left->right, backward: right->left, both: two-way"
    )
    duplicates: Literal["flag", "first", "allow"] = "flag"
    duplicate_order_by: Optional[str] = Field(None, description="Ordering expression used when duplicates=first")
    amount_left: Optional[str] = Field(None, description="Amount column for value metrics")
    amount_right: Optional[str] = None
    left_filter: Optional[str] = None
    right_filter: Optional[str] = None
    partitions: Optional[int] = Field(None, description="Co-partition both sides by key into N partitions before join")
    broadcast: Literal["none", "left", "right", "auto"] = "auto"
    persist: Optional[str] = "MEMORY_AND_DISK"
    register_views: bool = True
    output: OutputConfig = Field(default_factory=OutputConfig)
    checkpoint: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError(f"invalid leg name '{v}'")
        return v

    @field_validator("keys")
    @classmethod
    def _keys(cls, v: list[KeyMapping]) -> list[KeyMapping]:
        if not v:
            raise ValueError("a leg needs at least one key mapping")
        return v

    @model_validator(mode="after")
    def _logic(self) -> "LegConfig":
        src = self.source_names()
        if len(set(src)) != len(src):
            raise ValueError(f"leg '{self.name}': source names must be unique, got {src}")
        names = [r.name for r in self.match_rules]
        if "primary" in names or len(set(names)) != len(names):
            raise ValueError(f"leg '{self.name}': match rule names must be unique and not 'primary'")
        if self.compare_logic:
            known = set(self.compare_names())
            toks = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", self.compare_logic)) - {"AND", "OR", "NOT", "and", "or", "not",
                                                                                     "TRUE", "FALSE", "true", "false"}
            unknown = toks - known
            if unknown:
                raise ValueError(f"leg '{self.name}': compare_logic references unknown fields {sorted(unknown)}; "
                                 f"available: {sorted(known)} (give compare fields a 'name')")
        return self

    def compare_names(self) -> dict[str, int]:
        """identifier -> compare index (by explicit name, else left column name)."""
        out: dict[str, int] = {}
        for i, c in enumerate(self.compare):
            out.setdefault(c.name or c.left, i)
        return out

    def produced_views(self) -> list[str]:
        if not self.register_views:
            return []
        out = []
        for p in self.pairs():
            n = p.name
            out += [f"{n}_result", f"{n}_matched", f"{n}_mismatched", f"{n}_forward_unmatched",
                    f"{n}_backward_unmatched", f"{n}_exceptions", f"{n}_duplicates"]
        if self.additional_sources:
            out += [f"{self.name}_consolidated", f"{self.name}_consolidated_exceptions"]
        return out

    @property
    def multi_source(self) -> bool:
        return bool(self.additional_sources)

    def source_names(self) -> list[str]:
        """Short names of the compared sources, right source first."""
        return [self.right_name or self.right] + [s.name for s in self.additional_sources]

    def pairs(self) -> list["LegConfig"]:
        """The two-source comparisons this leg runs: anchor vs right, then anchor vs each additional source.

        Each pair is a full leg (keys, fallback rules, compare, duplicates, outputs). Pairs after the first are named
        '<leg>__<source>' and share the leg's output settings."""
        if not self.additional_sources:
            return [self]
        out = [self.model_copy(update={"additional_sources": []})]
        for s in self.additional_sources:
            out.append(self.model_copy(update={
                "name": f"{self.name}__{s.name}", "right": s.dataset, "right_name": s.name, "keys": s.keys,
                "join_condition": s.join_condition, "match_rules": s.match_rules, "compare": s.compare,
                "compare_logic": s.compare_logic, "direction": s.direction, "right_filter": s.filter,
                "amount_right": s.amount, "additional_sources": [], "description": f"{self.name}: anchor vs {s.name}",
                "left_filter": " AND ".join(f"({x})" for x in (self.left_filter, s.anchor_filter) if x) or None}))
        return out


# --------------------------------------------------------------------------- notifications / alerts
class NotificationConfig(StrictModel):
    always: list[str] = Field(default_factory=list)
    on_success: list[str] = Field(default_factory=list)
    on_failure: list[str] = Field(default_factory=list)
    on_alert: list[str] = Field(default_factory=list)
    cc: list[str] = Field(default_factory=list)
    subject: Optional[str] = Field(None, description="Templated subject")
    attach_exception_sample: bool = True
    sample_rows: int = 200
    include_ai_report: bool = True


class AlertConfig(StrictModel):
    min_match_rate: Optional[float] = Field(None, description="0..1 forward match rate floor per leg")
    max_exceptions: Optional[int] = None
    max_exception_rate: Optional[float] = None
    max_duration_minutes: Optional[float] = None
    anomaly_zscore: Optional[float] = 3.0
    lookback_runs: int = 30
    min_history: int = 5


class ResumeConfig(StrictModel):
    checkpoint_datasets: bool = True
    checkpoint_legs: bool = True
    checkpoint_format: Literal["parquet", "orc"] = "parquet"


class ExecutionConfig(StrictModel):
    """Per-recon override of HOW runs are launched (defaults come from RECONIX_* settings)."""

    launch_mode: Optional[Literal["python", "spark-submit", "ssh"]] = Field(
        None, description="ssh = remote into the Spark master/edge node and start the driver there")
    ssh_hosts: Optional[list[str]] = Field(None, description="e.g. ['spark-master-1', 'ops@spark-master-2:2222']")
    ssh_user: Optional[str] = None
    remote_mode: Optional[Literal["reconix", "spark-submit"]] = None
    remote_env_file: Optional[str] = None
    detach: Optional[bool] = None


# --------------------------------------------------------------------------- recon
class ReconConfig(StrictModel):
    recon_id: str = Field(..., description="Stable identifier, e.g. card_settlement_daily")
    name: str
    description: Optional[str] = None
    owner: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    version_comment: Optional[str] = None
    parameters: dict[str, Any] = Field(default_factory=dict, description="Default runtime parameters (overridable per run)")
    variables: dict[str, VariableValue] = Field(default_factory=dict)
    datasets: list[DatasetConfig]
    legs: list[LegConfig]
    pipeline: Optional[list[str]] = Field(None, description="Explicit stage order (dataset & leg names)")
    default_output: OutputConfig = Field(default_factory=OutputConfig, description="Defaults for legs without output")
    metrics_sink: Optional[SinkConfig] = Field(None, description="Write one metrics row per leg per run")
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    alerts: AlertConfig = Field(default_factory=AlertConfig)
    resume: ResumeConfig = Field(default_factory=ResumeConfig)
    spark_conf: dict[str, Any] = Field(default_factory=dict)
    execution: Optional[ExecutionConfig] = Field(None, description="Launch override (e.g. SSH into the Spark master)")

    @field_validator("recon_id")
    @classmethod
    def _rid(cls, v: str) -> str:
        if not re.match(r"^[A-Za-z0-9_\-]+$", v):
            raise ValueError("recon_id: letters, digits, '_' and '-' only")
        return v

    @model_validator(mode="after")
    def _graph(self) -> "ReconConfig":
        names = [d.name for d in self.datasets] + [l.name for l in self.legs]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate stage names: {sorted(dupes)}")
        order = self.stage_order()
        available: set[str] = set()
        ds_by = {d.name: d for d in self.datasets}
        leg_by = {l.name: l for l in self.legs}
        for stage in order:
            if stage in ds_by:
                d = ds_by[stage]
                for dep in d.depends_on:
                    if dep not in available:
                        raise ValueError(f"dataset '{d.name}' depends on '{dep}' which is not produced earlier")
                available.update({d.name, d.view_name})
            else:
                leg = leg_by[stage]
                for side in (leg.left, leg.right, *[s.dataset for s in leg.additional_sources]):
                    if side not in available:
                        raise ValueError(
                            f"leg '{leg.name}' references '{side}' which is not a dataset/view produced earlier "
                            f"in the pipeline (available: {sorted(available)})"
                        )
                available.update(leg.produced_views())
        return self

    def stage_order(self) -> list[str]:
        all_names = [d.name for d in self.datasets] + [l.name for l in self.legs]
        if self.pipeline:
            missing = set(all_names) - set(self.pipeline)
            unknown = set(self.pipeline) - set(all_names)
            if missing or unknown:
                raise ValueError(f"pipeline mismatch: missing={sorted(missing)} unknown={sorted(unknown)}")
            return list(self.pipeline)
        return all_names

    def dataset(self, name: str) -> Optional[DatasetConfig]:
        return next((d for d in self.datasets if d.name == name), None)

    def leg(self, name: str) -> Optional[LegConfig]:
        return next((l for l in self.legs if l.name == name), None)
