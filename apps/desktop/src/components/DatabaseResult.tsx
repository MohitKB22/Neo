/**
 * What a database answer is built from: the SQL that ran and the rows it read,
 * shown under the reply so the person can check the answer for themselves.
 */

import { useState } from 'react';
import { cell, toCsv, toTsv } from '@/lib/databases';
import type { DatabaseQueryResult, ToolResult } from '@/lib/types';
import { Chip, Icon } from './primitives';

/** Rows shown in the conversation; the rest go into the copy and the CSV. */
const VISIBLE_ROWS = 50;

interface DatabaseChange {
  database: string;
  sql: string;
  statement: string;
  table: string | null;
  rows_affected: number;
  duration_ms: number;
}

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function SqlBlock({ sql }: { sql: string }) {
  return (
    <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded-lg border border-graphite-800 bg-graphite-950/70 px-3 py-2 font-mono text-xs leading-relaxed text-graphite-300">
      {sql}
    </pre>
  );
}

function QueryCard({ result }: { result: DatabaseQueryResult }) {
  const [showSql, setShowSql] = useState(false);
  const [copied, setCopied] = useState(false);
  const visible = result.rows.slice(0, VISIBLE_ROWS);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(toTsv(result.columns, result.rows));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  };

  return (
    <section
      aria-label={`Rows from ${result.database}`}
      className="mt-3 overflow-hidden rounded-xl border border-graphite-800 bg-graphite-900/70"
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-graphite-800 px-3 py-2 text-xs">
        <Icon name="database" className="h-3.5 w-3.5 text-graphite-400" />
        <span className="font-medium text-graphite-200">{result.database}</span>
        <Chip tone="brand">read only</Chip>
        <span className="text-graphite-500">
          {result.row_count} {result.row_count === 1 ? 'row' : 'rows'}
          {result.truncated ? ' (first ones only)' : ''} · {result.duration_ms} ms
        </span>
        <span className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className="btn-quiet h-7 px-2 text-xs"
            onClick={() => setShowSql((open) => !open)}
            aria-expanded={showSql}
          >
            <Icon name="code" className="h-3.5 w-3.5" />
            {showSql ? 'Hide SQL' : 'Show SQL'}
          </button>
          {result.columns.length ? (
            <>
              <button
                type="button"
                className="btn-quiet h-7 px-2 text-xs"
                onClick={() => void copy()}
              >
                <Icon name={copied ? 'check' : 'copy'} className="h-3.5 w-3.5" />
                {copied ? 'Copied' : 'Copy table'}
              </button>
              <button
                type="button"
                className="btn-quiet h-7 px-2 text-xs"
                onClick={() =>
                  download(`${result.database}.csv`, toCsv(result.columns, result.rows))
                }
              >
                <Icon name="download" className="h-3.5 w-3.5" />
                Save as CSV
              </button>
            </>
          ) : null}
        </span>
      </header>

      {showSql ? (
        <div className="border-b border-graphite-800 p-3">
          <p className="mb-1.5 text-2xs text-graphite-500">
            {result.generated
              ? 'Written by the model on this computer, checked by Neo, run read-only:'
              : 'The SQL you typed, checked by Neo, run read-only:'}
          </p>
          <SqlBlock sql={result.sql} />
        </div>
      ) : null}

      {result.columns.length ? (
        <div className="max-h-80 overflow-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="sticky top-0 bg-graphite-900">
              <tr>
                {result.columns.map((column, index) => (
                  <th
                    key={`${column}-${index}`}
                    scope="col"
                    className="whitespace-nowrap border-b border-graphite-800 px-3 py-2 font-medium text-graphite-400"
                  >
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visible.map((row, rowIndex) => (
                <tr key={rowIndex} className="odd:bg-graphite-950/30">
                  {row.map((value, index) => (
                    <td
                      key={index}
                      className={`max-w-xs truncate px-3 py-1.5 font-mono ${
                        value === null ? 'text-graphite-600' : 'text-graphite-200'
                      }`}
                      title={cell(value)}
                    >
                      {value === null ? 'null' : cell(value)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {result.rows.length > VISIBLE_ROWS ? (
            <p className="border-t border-graphite-800 px-3 py-2 text-2xs text-graphite-500">
              Showing {VISIBLE_ROWS} of {result.rows.length}. Copy or save the table for all of
              them.
            </p>
          ) : null}
        </div>
      ) : (
        <p className="px-3 py-3 text-xs text-graphite-500">No rows matched.</p>
      )}
    </section>
  );
}

function ChangeCard({ change }: { change: DatabaseChange }) {
  return (
    <section
      aria-label={`Change in ${change.database}`}
      className="mt-3 space-y-2 rounded-xl border border-caution/30 bg-caution-soft/40 p-3"
    >
      <p className="flex items-center gap-2 text-xs text-graphite-200">
        <Icon name="database" className="h-3.5 w-3.5 text-caution" />
        <span className="font-medium">{change.database}</span>
        <span className="text-graphite-400">
          {change.statement} changed {change.rows_affected}{' '}
          {change.rows_affected === 1 ? 'row' : 'rows'}
          {change.table ? ` in ${change.table}` : ''} · {change.duration_ms} ms
        </span>
      </p>
      <SqlBlock sql={change.sql} />
    </section>
  );
}

/** Cards for the database steps of a reply, in order. Nothing for other tools. */
export function DatabaseResults({ results }: { results: ToolResult[] }) {
  const cards = results.filter(
    (r) => r.success && (r.tool_name === 'db.query' || r.tool_name === 'db.change') && r.data,
  );
  if (!cards.length) return null;
  return (
    <>
      {cards.map((result) =>
        result.tool_name === 'db.query' ? (
          <QueryCard key={result.call_id} result={result.data as DatabaseQueryResult} />
        ) : (
          <ChangeCard key={result.call_id} change={result.data as DatabaseChange} />
        ),
      )}
    </>
  );
}
