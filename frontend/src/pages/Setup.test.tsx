import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { aiSettings } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

async function fill(user: ReturnType<typeof userEvent.setup>, username: string, a: string, b: string) {
  await user.type(await screen.findByLabelText('Username'), username)
  await user.type(screen.getByLabelText('Password'), a)
  await user.type(screen.getByLabelText('Confirm password'), b)
  await user.click(screen.getByRole('button', { name: 'Create account' }))
}

describe('Setup', () => {
  it('shows the setup steps, with the account as the current one', async () => {
    stubApi({ 'GET /setup/status': { body: { admin_created: false } } })
    renderApp('/')
    const steps = await screen.findByRole('list', { name: 'Setup steps' })
    expect(steps.querySelector('[aria-current="step"]')).toHaveTextContent('Create the admin account')
  })

  it('blocks submit when passwords differ', async () => {
    const { sent } = stubApi({ 'GET /setup/status': { body: { admin_created: false } } })
    renderApp('/')
    await fill(userEvent.setup(), 'admin', 'correct horse', 'correct hors')
    expect(await screen.findByText("The two passwords don't match.")).toBeVisible()
    expect(sent('POST /setup/admin')).toHaveLength(0)
  })

  it('checks the username and password length before sending', async () => {
    const { sent } = stubApi({ 'GET /setup/status': { body: { admin_created: false } } })
    renderApp('/')
    await fill(userEvent.setup(), 'Not Valid', 'short', 'short')
    expect(screen.getByLabelText('Username')).toHaveAccessibleDescription(
      'Use 1 to 32 lowercase letters, numbers, dashes or underscores.',
    )
    expect(screen.getByLabelText('Password')).toHaveAccessibleDescription('Use at least 10 characters.')
    expect(sent('POST /setup/admin')).toHaveLength(0)
  })

  it('creates the account and goes on to connect an AI provider', async () => {
    let created = false
    const { sent } = stubApi({
      'GET /setup/status': () => ({ body: { admin_created: created } }),
      'POST /setup/admin': () => {
        created = true
        return { status: 201, body: ADMIN }
      },
      'GET /me': { body: ADMIN },
      'GET /settings/ai': { body: aiSettings() },
    })
    renderApp('/')
    await fill(userEvent.setup(), 'admin', 'correct horse', 'correct horse')
    expect(await screen.findByRole('heading', { name: 'Connect an AI provider' })).toBeVisible()
    expect(sent('POST /setup/admin')).toEqual([{ username: 'admin', password: 'correct horse' }])
  })

  it('asks for no setup token when the server does not need one', async () => {
    stubApi({ 'GET /setup/status': { body: { admin_created: false } } })
    renderApp('/')
    expect(await screen.findByLabelText('Username')).toBeVisible()
    expect(screen.queryByLabelText('Setup token')).not.toBeInTheDocument()
  })

  it('asks for the setup token, says where it is, and sends it', async () => {
    let created = false
    const { sent } = stubApi({
      'GET /setup/status': () => ({ body: { admin_created: created, token_required: !created } }),
      'POST /setup/admin': () => {
        created = true
        return { status: 201, body: ADMIN }
      },
      'GET /me': { body: ADMIN },
      'GET /settings/ai': { body: aiSettings() },
    })
    renderApp('/')
    const user = userEvent.setup()
    const field = await screen.findByLabelText('Setup token')
    expect(field).toHaveAccessibleDescription(/docker logs vegapunk/)
    await fill(user, 'admin', 'correct horse', 'correct horse')
    expect(field).toHaveAccessibleDescription('Enter the setup token.')
    expect(sent('POST /setup/admin')).toHaveLength(0)
    await user.type(field, ' tok-123 ')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('heading', { name: 'Connect an AI provider' })).toBeVisible()
    expect(sent('POST /setup/admin')).toEqual([
      { username: 'admin', password: 'correct horse', setup_token: 'tok-123' },
    ])
  })

  it("shows the server's message when the setup token is wrong", async () => {
    stubApi({
      'GET /setup/status': { body: { admin_created: false, token_required: true } },
      'POST /setup/admin': { status: 403, body: { detail: 'That setup token is not right.' } },
    })
    renderApp('/')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Setup token'), 'nope')
    await fill(user, 'admin', 'correct horse', 'correct horse')
    expect(await screen.findByText('That setup token is not right.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Go to sign in' })).not.toBeInTheDocument()
  })

  it("shows the server's message on 409 and offers a way out", async () => {
    let created = false
    stubApi({
      'GET /setup/status': () => ({ body: { admin_created: created } }),
      'POST /setup/admin': () => {
        created = true
        return { status: 409, body: { detail: 'The admin account already exists.' } }
      },
      'GET /me': { status: 401, body: { detail: 'Not signed in.' } },
    })
    renderApp('/')
    const user = userEvent.setup()
    await fill(user, 'admin', 'correct horse', 'correct horse')
    expect(await screen.findByText('The admin account already exists.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Go to sign in' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeVisible()
  })

  it('disables the button while the request is in flight', async () => {
    stubApi({
      'GET /setup/status': { body: { admin_created: false } },
      'POST /setup/admin': () => new Promise<never>(() => {}),
    })
    renderApp('/')
    await fill(userEvent.setup(), 'admin', 'correct horse', 'correct horse')
    expect(await screen.findByRole('button', { name: /Create account/ })).toBeDisabled()
  })

  it('moves on to Sign in when the browser drops the session', async () => {
    let created = false
    stubApi({
      'GET /setup/status': () => ({ body: { admin_created: created } }),
      'POST /setup/admin': () => {
        created = true
        return { status: 201, body: ADMIN }
      },
      'GET /me': { status: 401, body: { detail: 'Not signed in.' } },
    })
    renderApp('/')
    await fill(userEvent.setup(), 'admin', 'correct horse', 'correct horse')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeVisible()
  })

  it('counts characters, not UTF-16 units, like the server does', async () => {
    const { sent } = stubApi({ 'GET /setup/status': { body: { admin_created: false } } })
    renderApp('/')
    const fiveEmoji = '\u{1F600}'.repeat(5)
    await fill(userEvent.setup(), 'admin', fiveEmoji, fiveEmoji)
    expect(screen.getByLabelText('Password')).toHaveAccessibleDescription('Use at least 10 characters.')
    expect(sent('POST /setup/admin')).toHaveLength(0)
  })

  it('marks the new password for password managers and keeps them out of the setup token', async () => {
    stubApi({ 'GET /setup/status': { body: { admin_created: false, token_required: true } } })
    renderApp('/')
    const token = await screen.findByLabelText('Setup token')
    expect(token).toHaveAttribute('autocomplete', 'off')
    expect(token).toHaveAttribute('data-1p-ignore')
    expect(token).toHaveAttribute('data-lpignore', 'true')
    expect(token).toHaveAttribute('data-bwignore')
    expect(screen.getByLabelText('Username')).toHaveAttribute('autocomplete', 'username')
    for (const label of ['Password', 'Confirm password']) {
      const field = screen.getByLabelText(label)
      expect(field).toHaveAttribute('autocomplete', 'new-password')
      expect(field).toHaveAttribute('minlength', '10')
      expect(field).toHaveAttribute('passwordrules', 'minlength: 10;')
    }
  })
})
