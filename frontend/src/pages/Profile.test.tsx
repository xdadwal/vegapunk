import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ADMIN, renderApp, stubApi } from '../test-utils'

const SESSIONS = {
  expires_at: '2026-12-26T15:00:00Z',
  others: 2,
  session_lifetime: 30 * 86400,
  max_failures: 5,
  lockout: 900,
}

function signedIn(extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /me/sessions': { body: SESSIONS },
    ...extra,
  })
}

describe('Profile', () => {
  it('saves details and updates the sidebar name', async () => {
    const { sent } = signedIn({
      'PATCH /me': ({ body }) => ({ body: { ...ADMIN, ...(body as object) } }),
    })
    renderApp('/profile')
    const user = userEvent.setup()
    const name = await screen.findByLabelText('Display name')
    await user.clear(name)
    await user.type(name, 'Akira')
    await user.click(screen.getByRole('button', { name: 'Save details' }))
    expect((await screen.findAllByText('Details saved'))[0]).toBeVisible()
    expect(sent('PATCH /me')).toEqual([{ display_name: 'Akira', username: 'admin' }])
    expect(screen.getByRole('button', { name: /Akira/ })).toBeVisible()
  })

  it('checks details before sending', async () => {
    const { sent } = signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    const name = await screen.findByLabelText('Display name')
    await user.clear(name)
    await user.type(name, '   ')
    await user.clear(screen.getByLabelText('Username'))
    await user.type(screen.getByLabelText('Username'), 'Not Valid')
    await user.click(screen.getByRole('button', { name: 'Save details' }))
    expect(screen.getByLabelText('Display name')).toHaveAccessibleDescription('Enter a name of 1 to 64 characters.')
    expect(screen.getByLabelText('Username')).toHaveAccessibleDescription(
      'Use 1 to 32 lowercase letters, numbers, dashes or underscores.',
    )
    expect(sent('PATCH /me')).toHaveLength(0)
  })

  it("shows the server's message when saving fails", async () => {
    signedIn({ 'PATCH /me': { networkError: true } })
    renderApp('/profile')
    await userEvent.type(await screen.findByLabelText('Display name'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Save details' }))
    expect(await screen.findByText("Couldn't reach the server.")).toBeVisible()
  })

  it('changes the password and clears the fields', async () => {
    const { sent } = signedIn({ 'POST /me/password': { status: 204 } })
    renderApp('/profile')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), 'battery staple')
    await user.type(screen.getByLabelText('Confirm new password'), 'battery staple')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect((await screen.findAllByText('Password changed'))[0]).toBeVisible()
    expect(sent('POST /me/password')).toEqual([{ current_password: 'correct horse', new_password: 'battery staple' }])
    expect(screen.getByLabelText('Current password')).toHaveValue('')
    expect(screen.getByLabelText('New password')).toHaveValue('')
  })

  it("shows the server's message for a wrong current password", async () => {
    signedIn({
      'POST /me/password': { status: 400, body: { detail: "Your current password doesn't match." } },
    })
    renderApp('/profile')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Current password'), 'wrong')
    await user.type(screen.getByLabelText('New password'), 'battery staple')
    await user.type(screen.getByLabelText('Confirm new password'), 'battery staple')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByLabelText('Current password')).toHaveAccessibleDescription(
      "Your current password doesn't match.",
    )
    expect(screen.queryByText(/Password changed/)).not.toBeInTheDocument()
  })

  it('blocks a mismatched confirmation without calling the API', async () => {
    const { sent } = signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), 'battery staple')
    await user.type(screen.getByLabelText('Confirm new password'), 'battery stapl')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(screen.getByLabelText('Confirm new password')).toHaveAccessibleDescription("The two passwords don't match.")
    expect(sent('POST /me/password')).toHaveLength(0)
  })

  it('blocks a short new password without calling the API', async () => {
    const { sent } = signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), 'short')
    await user.type(screen.getByLabelText('Confirm new password'), 'short')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(screen.getByLabelText('New password')).toHaveAccessibleDescription('Use at least 10 characters.')
    expect(sent('POST /me/password')).toHaveLength(0)
  })

  it('sends you to Sign in if the session ended while you were on the page', async () => {
    let signedOut = false
    signedIn({
      'GET /me': () => (signedOut ? { status: 401, body: { detail: 'Not signed in.' } } : { body: ADMIN }),
      'PATCH /me': () => {
        signedOut = true
        return { status: 401, body: { detail: 'Not signed in.' } }
      },
    })
    renderApp('/profile')
    await userEvent.type(await screen.findByLabelText('Display name'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Save details' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeVisible()
  })

  it('counts characters, not UTF-16 units, in the new password', async () => {
    const { sent } = signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    const fiveEmoji = '\u{1F600}'.repeat(5)
    await user.type(await screen.findByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), fiveEmoji)
    await user.type(screen.getByLabelText('Confirm new password'), fiveEmoji)
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(screen.getByLabelText('New password')).toHaveAccessibleDescription('Use at least 10 characters.')
    expect(sent('POST /me/password')).toHaveLength(0)
  })

  it('marks unsaved details as edited, and Reset puts them back', async () => {
    signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    const save = await screen.findByRole('button', { name: 'Save details' })
    expect(save).toBeDisabled()
    expect(screen.getByRole('heading', { name: 'Details' })).toBeVisible()
    await user.type(screen.getByLabelText('Display name'), '!')
    expect(screen.getByRole('heading', { name: /^Details\s*· edited$/ })).toBeVisible()
    expect(save).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.getByLabelText('Display name')).toHaveValue(ADMIN.display_name)
    expect(save).toBeDisabled()
  })

  it('checks a field when you leave it', async () => {
    signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('New password'), 'short')
    await user.tab()
    expect(screen.getByLabelText('New password')).toHaveAccessibleDescription('Use at least 10 characters.')
    await user.clear(screen.getByLabelText('Username'))
    await user.type(screen.getByLabelText('Username'), 'Not Valid')
    await user.tab()
    expect(screen.getByLabelText('Username')).toHaveAccessibleDescription(
      'Use 1 to 32 lowercase letters, numbers, dashes or underscores.',
    )
  })

  it('shows and hides the passwords', async () => {
    signedIn()
    renderApp('/profile')
    const user = userEvent.setup()
    const next = await screen.findByLabelText('New password')
    expect(next).toHaveAttribute('type', 'password')
    await user.click(screen.getByRole('switch', { name: 'Show passwords' }))
    expect(next).toHaveAttribute('type', 'text')
    expect(screen.getByLabelText('Current password')).toHaveAttribute('type', 'text')
  })

  it('says how to reset a forgotten password', async () => {
    signedIn()
    renderApp('/profile')
    expect(await screen.findByText('docker exec -it vegapunk python -m vegapunk reset-password')).toBeVisible()
  })

  it('shows the account, this sign-in and the sign-in limits', async () => {
    signedIn()
    renderApp('/profile')
    const facts = await screen.findByText('Other sign-ins')
    const list = facts.closest('dl') as HTMLElement
    expect(list).toHaveTextContent('Password last changedNot since the account was created')
    expect(list).toHaveTextContent('This sign-in endsDec 26, 3:00 PM UTC')
    expect(list).toHaveTextContent('Other sign-ins2 other browsers')
    expect(
      screen.getByText((_, el) => el?.tagName === 'P' && /A sign-in lasts 30 days/.test(el.textContent ?? '')),
    ).toHaveTextContent('After 5 wrong passwords in a row, sign-in pauses for 15 minutes.')
    expect(screen.getByRole('link', { name: 'change it in Settings, Limits' })).toHaveAttribute(
      'href',
      '/settings?tab=limits&open=sign_in',
    )
  })

  it('signs out the other sign-ins after asking', async () => {
    let others = 2
    const { sent } = signedIn({
      'GET /me/sessions': () => ({ body: { ...SESSIONS, others } }),
      'POST /me/sessions/sign-out-others': () => {
        others = 0
        return { status: 204 }
      },
    })
    renderApp('/profile')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Sign out other sign-ins' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Sign out other sign-ins?' })
    await user.click(within(dialog).getByRole('button', { name: 'Sign out other sign-ins' }))
    expect((await screen.findAllByText('Other sign-ins signed out'))[0]).toBeVisible()
    expect(sent('POST /me/sessions/sign-out-others')).toHaveLength(1)
    expect(await screen.findByText('None')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Sign out other sign-ins' })).toBeDisabled()
  })

  it('reads the sign-in count again after a password change', async () => {
    let others = 1
    signedIn({
      'GET /me/sessions': () => ({ body: { ...SESSIONS, others } }),
      'POST /me/password': () => {
        others = 0
        return { status: 204 }
      },
      'GET /me': () => ({ body: { ...ADMIN, password_changed_at: others === 0 ? '2026-12-07T09:00:00Z' : null } }),
    })
    renderApp('/profile')
    const user = userEvent.setup()
    expect(await screen.findByText('1 other browser')).toBeVisible()
    await user.type(screen.getByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), 'battery staple')
    await user.type(screen.getByLabelText('Confirm new password'), 'battery staple')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByText('None')).toBeVisible()
  })

  it('tells password managers which account the new password is for', async () => {
    signedIn()
    renderApp('/profile')
    const current = await screen.findByLabelText('Current password')
    const form = current.closest('form') as HTMLFormElement
    const account = form.querySelector('input[autocomplete="username"]') as HTMLInputElement
    expect(account).not.toBeVisible()
    expect(account).toHaveValue(ADMIN.username)
    expect(current).toHaveAttribute('autocomplete', 'current-password')
    for (const label of ['New password', 'Confirm new password']) {
      const field = screen.getByLabelText(label)
      expect(field).toHaveAttribute('autocomplete', 'new-password')
      expect(field).toHaveAttribute('passwordrules', 'minlength: 10;')
    }
  })

  it('turns the passwords back into password fields before sending', async () => {
    signedIn({ 'POST /me/password': () => new Promise(() => {}) as never })
    renderApp('/profile')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('switch', { name: 'Show passwords' }))
    await user.type(screen.getByLabelText('Current password'), 'correct horse')
    await user.type(screen.getByLabelText('New password'), 'battery staple')
    await user.type(screen.getByLabelText('Confirm new password'), 'battery staple')
    expect(screen.getByLabelText('New password')).toHaveAttribute('type', 'text')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(screen.getByLabelText('New password')).toHaveAttribute('type', 'password')
  })
})
