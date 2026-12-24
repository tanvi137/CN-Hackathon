import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  academicLevels, emptyProjectForm, projectFieldErrors, projectFormFromRecord, projectPayload, validateProjectForm,
} from '../src/services/studioProjectForm.js'
import { apiRequest } from '../src/services/apiRequest.js'

const valid = (level) => ({
  ...emptyProjectForm, title: 'Research workspace', academic_level: level, domain: 'Education', project_type: 'Research',
  problem_statement: 'Students need a way to organize their research.',
  proposed_solution: 'A workspace for reviewing research evidence.',
  objectives: [{ text: 'Organize evidence', criteria: 'Find a source' }],
})

test('all seven academic choices validate and serialize to backend enum values', () => {
  assert.deepEqual(academicLevels.map(([value]) => value), [
    'high_school', 'undergraduate_year_1', 'undergraduate_year_2', 'undergraduate_year_3',
    'undergraduate_year_4', 'masters', 'phd',
  ])
  for (const [value] of academicLevels) {
    const form = valid(value)
    assert.deepEqual(validateProjectForm(form), {})
    assert.equal(projectPayload(form).academic_level, value)
  }
  assert.ok(validateProjectForm(valid('')).academic_level)
  assert.ok(validateProjectForm(valid('Undergraduate · Year 1')).academic_level)
})

test('required fields and nested objectives report errors without changing the form', () => {
  const form = { ...valid('masters'), title: '  ab ', domain: ' x ', objectives: [{ text: ' ', criteria: '' }] }
  const errors = validateProjectForm(form)
  assert.ok(errors.title)
  assert.ok(errors.domain)
  assert.ok(errors['objectives.0.text'])
  assert.equal(form.title, '  ab ')
  assert.equal(form.academic_level, 'masters')
})

test('editing preserves context, period and objective success criteria', () => {
  const record = {
    ...projectPayload(valid('phd')), academic_period: { year_label: '2026', semester_or_term: 'Fall' },
    additional_context: { description: 'A study', intended_users: 'Students' },
  }
  const payload = projectPayload(projectFormFromRecord(record))
  assert.deepEqual(payload.academic_period, record.academic_period)
  assert.deepEqual(payload.additional_context, record.additional_context)
  assert.deepEqual(payload.objectives, record.objectives)
})

test('API validation issues are retained and mapped to form fields', async () => {
  const originalFetch = globalThis.fetch
  try {
    globalThis.fetch = async () => Response.json({ detail: [
      { loc: ['body', 'academic_level'], msg: 'Select a valid level' },
      { loc: ['body', 'objectives', 0, 'success_criteria', 1], msg: 'Too long' },
      { loc: ['body', 'academic_period', 'semester_or_term'], msg: 'Too long' },
    ] }, { status: 422 })
    await assert.rejects(apiRequest('/api/studio/projects', { method: 'POST', body: {} }), (error) => {
      assert.equal(error.status, 422)
      assert.deepEqual(projectFieldErrors(error.issues), {
        academic_level: 'Select a valid level', 'objectives.0.criteria': 'Too long', semester: 'Too long',
      })
      return true
    })
  } finally { globalThis.fetch = originalFetch }
})
