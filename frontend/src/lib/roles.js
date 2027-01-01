// What a worker's role is called on screen. One list, because the shell and
// the sign-in page both name roles and must not disagree.
export const ROLES = {
  cho: 'CHPS worker',
  nutrition_officer: 'Nutrition officer',
  nutritionist: 'Nutrition officer',
  nurse: 'On-call nurse',
  admin: 'Supervisor',
}

export const roleName = (role) => ROLES[role] || 'CHPS worker'
