// Pair across two traces of the same workload. A thread pool may move a
// whole task to another TID, but sibling call order is only valid in one thread.
export function pairStages(current, reference) {
  const pairs = new Map();
  function index(rows) {
    const children = new Map(),
      ids = new Set();
    if (new Set(rows.map((x) => x.trace_id)).size !== 1) return null;
    for (const s of rows) {
      if (!s.span_id || ids.has(s.span_id)) return null;
      ids.add(s.span_id);
      const parent = s.parent_span_id ?? null;
      if (!children.has(parent)) children.set(parent, new Map());
      const byType = children.get(parent);
      const k = JSON.stringify([
        s.device_id,
        s.agent_instance,
        s.process_instance_id,
        s.pipeline,
        s.stage,
        s.attributes?.stage_instance_id ?? null,
        s.attributes?.call_site ?? null,
      ]);
      if (!byType.has(k)) byType.set(k, []);
      byType.get(k).push(s);
    }
    return children;
  }
  const a = index(current),
    b = index(reference);
  if (!a || !b) return pairs;
  const order = (rows) => {
    rows.sort((x, y) => x.start_ns - y.start_ns);
    return (
      rows.length === 1 ||
      (rows[0].thread_id != null &&
        rows.every(
          (s, i) =>
            s.thread_id === rows[0].thread_id &&
            Number.isFinite(s.start_ns) &&
            Number.isFinite(s.end_ns) &&
            (!i ||
              (s.start_ns > rows[i - 1].start_ns &&
                s.start_ns >= rows[i - 1].end_ns)),
        ))
    );
  };
  const todo = [[null, null]];
  while (todo.length) {
    const [x, y] = todo.pop();
    for (const [key, left] of a.get(x) ?? []) {
      const right = b.get(y)?.get(key);
      if (
        !right ||
        left.length !== right.length ||
        !order(left) ||
        !order(right)
      )
        continue;
      left.forEach((s, i) => {
        pairs.set(s.span_id, right[i]);
        todo.push([s.span_id, right[i].span_id]);
      });
    }
  }
  return pairs;
}

// The union, clipped to the parent, excludes parallel overlap only once.
// Uncovered time may include uninstrumented work, blocking or preemption.
export function uncoveredMs(root, spans) {
  if (
    !root ||
    !Number.isFinite(root.start_ns) ||
    !Number.isFinite(root.end_ns) ||
    root.end_ns < root.start_ns
  )
    return null;
  const intervals = spans
    .filter(
      (s) =>
        s.parent_span_id === root.span_id &&
        s.trace_id === root.trace_id &&
        s.device_id === root.device_id &&
        s.agent_instance === root.agent_instance &&
        s.process_instance_id === root.process_instance_id,
    )
    .sort((a, b) => a.start_ns - b.start_ns);
  if (!intervals.length) return null;
  let cursor = root.start_ns,
    covered = 0;
  for (const item of intervals) {
    if (
      !Number.isFinite(item.start_ns) ||
      !Number.isFinite(item.end_ns) ||
      item.end_ns < item.start_ns
    )
      return null;
    const end = Math.min(root.end_ns, item.end_ns);
    covered += Math.max(0, end - Math.max(cursor, item.start_ns));
    cursor = Math.max(cursor, end);
  }
  return (root.end_ns - root.start_ns - covered) / 1e6;
}
