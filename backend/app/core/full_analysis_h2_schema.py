"""Exact h2 additive contract shared with the stable, generation-disabled image."""
from __future__ import annotations
from typing import Any
from sqlalchemy import text

H2_HEAD='h2c3d4e5f6g7'
_H2=text("""
 SELECT to_regclass('full_analysis_user_jobs') IS NOT NULL
 AND (SELECT count(*) FROM pg_attribute a WHERE a.attrelid=to_regclass('full_analysis_user_jobs')
       AND a.attnum>0 AND NOT a.attisdropped)=9
 AND NOT EXISTS (
   SELECT 1 FROM (VALUES
    ('id','uuid'),('owner_id','uuid'),('request_key','uuid'),('run_id','uuid'),
    ('kind','character varying(16)'),('input_sha256','character varying(64)'),
    ('payload','jsonb'),('payload_sha256','character varying(64)'),('created_at','timestamp with time zone')
   ) expected(name,kind) WHERE NOT EXISTS (
    SELECT 1 FROM pg_attribute a WHERE a.attrelid=to_regclass('full_analysis_user_jobs')
     AND a.attname=expected.name AND a.attnotnull AND format_type(a.atttypid,a.atttypmod)=expected.kind))
 AND NOT EXISTS (
   SELECT 1 FROM (VALUES ('p','PRIMARY KEY (id)'),('u','UNIQUE (owner_id, request_key)'),
    ('u','UNIQUE (run_id)'),('f','FOREIGN KEY (owner_id) REFERENCES app_users(id) ON DELETE RESTRICT'),
    ('f','FOREIGN KEY (run_id) REFERENCES full_analysis_runs(id) ON DELETE RESTRICT')) expected(kind,definition)
   WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conrelid=to_regclass('full_analysis_user_jobs')
    AND c.contype::text=expected.kind AND c.convalidated AND pg_get_constraintdef(c.oid)=expected.definition))
 AND (SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
   WHERE t.tgrelid=to_regclass('full_analysis_user_jobs') AND NOT t.tgisinternal
    AND t.tgenabled IN ('O','A') AND p.proname='reject_full_analysis_artifact_change'
    AND regexp_replace(p.prosrc,'[[:space:]]','','g')=
     'BEGINRAISEEXCEPTION''FULL_ANALYSIS_ARTIFACT_APPEND_ONLY''USINGERRCODE=''23000'';END'
    AND ((t.tgname='immutable_full_analysis' AND t.tgtype=27)
      OR (t.tgname='immutable_full_analysis_truncate' AND t.tgtype=34)))=2
""")


async def valid(connection:Any) -> bool:
    return bool(await connection.scalar(_H2))
