// What a 401 means depends on whether we sent a token with the request.
//
// Every 401 used to be reported as "Session expired", including the one that
// answers a wrong phone number or PIN at sign-in. A worker who mistyped her
// number was told her session had expired, on a screen where she had no
// session, and tried the same number again until the lockout.
//
// With a token: the server no longer accepts it, so the session is over.
// Without one: the server refused what was typed, and its own words say why.

export function refusal(detail, sentToken) {
  if (sentToken) return { message: 'Session expired', signOut: true }
  return {
    message: detail || 'That phone number and PIN do not match.',
    signOut: false,
  }
}
