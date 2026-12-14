## Linked issue

Closes #

## What changed and why

<!-- A short description of the change. Explain anything a reviewer might not expect. -->

## How it was tested

<!-- Tick everything you ran, and describe any manual testing. -->

- [ ] `python manage.py test tests`
- [ ] `node --test tests/*.test.js`
- [ ] `cd blockchain && npx hardhat test`
- [ ] Tried it manually in conventional mode
- [ ] Tried it manually in blockchain mode

## Screenshots

<!-- Required for UI changes: before and after, light and dark mode. Delete this section otherwise. -->

## Checklist

- [ ] I was assigned to the linked issue
- [ ] This pull request changes only what the issue needs
- [ ] I added or updated tests
- [ ] I updated the docs (README, `docs/`, `.env.example`) if behaviour or settings changed
- [ ] Model changes include a migration (`python manage.py makemigrations`)
- [ ] Contract changes include re-exported ABIs (`cd blockchain && npm run export-abi`)
- [ ] I understand every line of this change and have run it myself
