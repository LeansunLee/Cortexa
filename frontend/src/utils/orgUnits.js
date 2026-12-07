// Shared helpers for department-scoped batch dispatch.

export function orderedUnits(units) {
  const byParent = new Map()
  for (const unit of units) {
    const key = unit.parent_id || ''
    if (!byParent.has(key)) byParent.set(key, [])
    byParent.get(key).push(unit)
  }
  for (const list of byParent.values()) {
    list.sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0) || String(a.name).localeCompare(String(b.name), 'zh-CN'))
  }
  const out = []
  const seen = new Set()
  const walk = (parent, depth) => {
    for (const unit of byParent.get(parent) || []) {
      if (seen.has(unit.id)) continue
      seen.add(unit.id)
      out.push({ ...unit, depth })
      walk(unit.id, depth + 1)
    }
  }
  walk('', 0)
  for (const unit of units) if (!seen.has(unit.id)) out.push({ ...unit, depth: 0 })
  return out
}

export function subtreeIds(roots, units) {
  const active = new Set(units.filter(unit => unit.status === 'active').map(unit => unit.id))
  const children = new Map()
  for (const unit of units) {
    if (!active.has(unit.id) || !active.has(unit.parent_id)) continue
    if (!children.has(unit.parent_id)) children.set(unit.parent_id, [])
    children.get(unit.parent_id).push(unit.id)
  }
  const closure = new Set()
  const stack = [...new Set(roots)].filter(id => active.has(id))
  while (stack.length) {
    const current = stack.pop()
    if (closure.has(current)) continue
    closure.add(current)
    stack.push(...(children.get(current) || []))
  }
  return closure
}

export function membersInUnits(roots, units, members) {
  if (!roots?.length) return []
  const closure = subtreeIds(roots, units)
  const seen = new Set()
  return members.filter(member => {
    if (!member.org_unit_id || !closure.has(member.org_unit_id)) return false
    if (member.org_unit_status && member.org_unit_status !== 'active') return false
    if (seen.has(member.user_id)) return false
    seen.add(member.user_id)
    return true
  })
}

export function unitPath(unitId, units) {
  const byId = new Map(units.map(unit => [unit.id, unit]))
  const names = []
  let current = byId.get(unitId)
  const seen = new Set()
  while (current && !seen.has(current.id)) {
    seen.add(current.id)
    names.unshift(current.name)
    current = current.parent_id ? byId.get(current.parent_id) : null
  }
  return names.join(' / ')
}