import { ApiError } from './apiRequest.js'
import { participantApi, readParticipantToken } from './participantApi.js'

export async function loadStudentProfile(token) {
  if (!token) throw new ApiError('Sign in to continue.', 401)
  const user = await participantApi.profile(token)
  if (user.role !== 'student') {
    throw new ApiError('This area is available to Student accounts. Use the Admin portal for administrator access.', 403)
  }
  if (readParticipantToken() !== token) throw new ApiError('Your session has changed. Sign in again.', 401)
  return user
}
