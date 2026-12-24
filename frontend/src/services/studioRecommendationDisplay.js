const titles = {
  problem_clarity: 'Clarify the problem statement',
  objectives_success: 'Define measurable success criteria',
  innovation_originality: 'Explain what makes the approach distinctive',
  technical_implementation: 'Provide technical implementation evidence',
  feasibility_constraints: 'Document feasibility and constraints',
  problem_solving: 'Explain and test the problem-solving approach',
  usability_user_fit: 'Add evidence of intended-user fit',
  documentation_completeness: 'Improve project documentation',
}

const guidance = [
  'Start with one small, clearly testable step.',
  'Start with a clear step and explain how you will check it.',
  'Use a short sequence of steps and record the result of each check.',
  'Choose a suitable method, justify it, and record measurable results.',
  'Compare appropriate methods and document evidence for the result.',
  'Select and justify a rigorous method, then document its limits and results.',
  'Critically justify the method, test its limitations, and distinguish evidence from interpretation.',
  'Use the supplied project context and make each next step testable.',
]

export function recommendationTitle(record, criterionKey, criterionName) {
  const title = record?.title || ''
  if (!/^(provide the missing evidence|strengthen the project evidence)$/i.test(title.trim())) return title
  return titles[criterionKey] || (criterionName ? `Improve ${criterionName}` : title)
}

// Historical rationales include a serialized context dump. Keep the actual
// finding visible without repeating that dump in every card.
export function recommendationText(value) {
  if (typeof value !== 'string') return ''
  let text = value.split(' Project context considered:')[0].trim()
  for (const prefix of guidance) if (text.startsWith(prefix)) text = text.slice(prefix.length).trim()
  text = text.replace(/ Check the change against the project's stated objectives and evaluation expectations\.$/, '')
  try {
    const parsed = JSON.parse(text)
    if (typeof parsed === 'string') return parsed
    if (Array.isArray(parsed)) return parsed.map(recommendationText).filter(Boolean).join('\n')
    if (parsed && typeof parsed === 'object') {
      return ['text', 'action', 'description', 'recommendation', 'steps'].flatMap((key) =>
        typeof parsed[key] === 'string' ? [recommendationText(parsed[key])]
          : Array.isArray(parsed[key]) ? parsed[key].map(recommendationText) : []
      ).filter(Boolean).join('\n')
    }
    return ''
  } catch {
    // Never render a malformed JSON dump as student-facing guidance.
    return /^[{[]/.test(text) ? '' : text
  }
}

export function recommendationActions(value) {
  return recommendationText(value).split(/\n+/).map((line) => line.trim().replace(/^[-*]\s+/, '')).filter(Boolean)
}
