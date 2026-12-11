# Xephem

Chimera controller integrating XEphem via FIFOs

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera).

## Installation

```bash
pip install -U chimera_xephem
```

Or install from source:

```bash
pip install -U git+https://github.com/astroufsc/chimera-xephem.git
```

## Configuration Example

Add the following to your `chimera.config` file:




```yaml
controllers:
    - name: xephem
      type: XEphem
      telescope: /Telescope/0
      fifo_dir: /usr/local/share/xephem/fifos
      position_update_frequency: 0  # Hz; 0 = update the marker only after slews
```


## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-xephem.git
cd chimera-xephem

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-xephem
