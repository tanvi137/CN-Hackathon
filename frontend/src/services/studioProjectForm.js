export const academicLevels = [
  ['high_school', 'High School'],
  ['undergraduate_year_1', 'Undergraduate · Year 1'],
  ['undergraduate_year_2', 'Undergraduate · Year 2'],
  ['undergraduate_year_3', 'Undergraduate · Year 3'],
  ['undergraduate_year_4', 'Undergraduate · Year 4'],
  ['masters', "Master's"],
  ['phd', 'PhD'],
]

export const emptyProjectForm = {
  title: '', category: 'Academic project', academic_level: '', domain: '', project_type: '',
  description: '', problem_statement: '', objectives: [{ text: '', criteria: '' }],
  proposed_solution: '', technical_approach: '', academic_period: '', semester: '',
  constraints: '', evaluation_expectations: '', additional_context: '', _context: {},
}

const lines = (value) => value.split('\n').map((line) => line.trim()).filter(Boolean)

export function projectPayload(form) {
  const context = { ...form._context }
  for (const [key, value] of [['description', form.description], ['notes', form.additional_context]]) {
    if (value.trim()) context[key] = value.trim()
    else delete context[key]
  }
  return {
    title: form.title.trim(), category: form.category.trim(), academic_level: form.academic_level,
    academic_period: form.academic_period.trim() || form.semester.trim()
      ? { year_label: form.academic_period.trim() || null, semester_or_term: form.semester.trim() || null }
      : null,
    domain: form.domain.trim(), project_type: form.project_type.trim(),
    problem_statement: form.problem_statement.trim(),
    objectives: form.objectives.map((item) => ({ text: item.text.trim(), success_criteria: lines(item.criteria) })),
    proposed_solution: form.proposed_solution.trim(), technical_approach: form.technical_approach.trim() || null,
    constraints: lines(form.constraints), evaluation_expectations: lines(form.evaluation_expectations),
    additional_context: Object.keys(context).length ? context : null,
  }
}

export function projectFormFromRecord(project) {
  return {
    title: project.title, category: project.category || 'Academic project', academic_level: project.academic_level || '',
    domain: project.domain || '', project_type: project.project_type || '', description: project.additional_context?.description || '',
    problem_statement: project.problem_statement || '',
    objectives: Array.isArray(project.objectives) && project.objectives.length
      ? project.objectives.map((item) => ({ text: item.text || '', criteria: (item.success_criteria || []).join('\n') }))
      : [{ text: typeof project.objectives === 'string' ? project.objectives : '', criteria: '' }],
    proposed_solution: project.proposed_solution || '', technical_approach: project.technical_approach || '',
    academic_period: project.academic_period?.year_label || '', semester: project.academic_period?.semester_or_term || '',
    constraints: (project.constraints || []).join('\n'), evaluation_expectations: (project.evaluation_expectations || []).join('\n'),
    additional_context: project.additional_context?.notes || '', _context: project.additional_context || {},
  }
}

export function validateProjectForm(form) {
  const errors = {}
  for (const [key, min, max] of [
    ['title', 3, 180], ['category', 2, 80], ['domain', 2, 120], ['project_type', 2, 80],
    ['problem_statement', 10, 20000], ['proposed_solution', 10, 20000],
  ]) {
    const length = form[key].trim().length
    if (length < min || length > max) errors[key] = `Enter ${min} to ${max} characters.`
  }
  if (!academicLevels.some(([value]) => value === form.academic_level)) errors.academic_level = 'Select an academic level.'
  for (const [key, max] of [['academic_period', 24], ['semester', 40], ['description', 1000], ['additional_context', 1000], ['technical_approach', 20000]]) {
    if (form[key].trim().length > max) errors[key] = `Use at most ${max} characters.`
  }
  for (const key of ['constraints', 'evaluation_expectations']) {
    const entries = lines(form[key])
    if (entries.length > 20 || entries.some((entry) => entry.length > 1000)) errors[key] = 'Use up to 20 entries of 1 to 1000 characters each.'
  }
  form.objectives.forEach((item, index) => {
    if (!item.text.trim() || item.text.trim().length > 500) errors[`objectives.${index}.text`] = 'Enter an objective of 1 to 500 characters.'
    const criteria = lines(item.criteria)
    if (criteria.length > 10 || criteria.some((entry) => entry.length > 300)) errors[`objectives.${index}.criteria`] = 'Use up to 10 entries of 1 to 300 characters each.'
  })
  return errors
}

export function projectFieldErrors(issues = []) {
  const errors = {}
  for (const issue of issues) {
    const loc = (issue.loc || issue.location || []).filter((part) => part !== 'body')
    let key = loc[0]
    if (key === 'academic_period') key = loc[1] === 'semester_or_term' ? 'semester' : 'academic_period'
    else if (key === 'additional_context') key = loc[1] === 'description' ? 'description' : 'additional_context'
    else if (key === 'objectives' && typeof loc[1] === 'number') key = `objectives.${loc[1]}.${loc[2] === 'success_criteria' ? 'criteria' : 'text'}`
    if (typeof key === 'string' && !errors[key]) errors[key] = issue.msg || issue.message || 'Invalid value.'
  }
  return errors
}
