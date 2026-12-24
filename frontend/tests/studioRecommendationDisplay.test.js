import test from 'node:test'
import assert from 'node:assert/strict'
import { recommendationActions, recommendationText, recommendationTitle } from '../src/services/studioRecommendationDisplay.js'

test('historical generic titles use the actual criterion', () => {
  assert.equal(recommendationTitle({ title: 'Provide the missing evidence' }, 'technical_implementation'), 'Provide technical implementation evidence')
  assert.equal(recommendationTitle({ title: 'Run a pilot' }, 'technical_implementation'), 'Run a pilot')
})

test('historical context and guidance do not overwhelm evidence and actions', () => {
  assert.equal(recommendationText('The method lacks validation. Project context considered: Objectives: [{"text":"x"}]'), 'The method lacks validation.')
  assert.deepEqual(recommendationActions('Start with one small, clearly testable step. Compare samples. Check the change against the project\'s stated objectives and evaluation expectations.'), ['Compare samples.'])
  assert.equal(recommendationText('{"steps":["Test the model","Record results"]}'), 'Test the model\nRecord results')
  assert.equal(recommendationText('{"broken":'), '')
})
