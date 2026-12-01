# Generate Terraform Monitors and Dashboards

Python scripts that fetch monitors and dashboards from the Groundcover API and generate Terraform configuration for managing them as infrastructure-as-code.

Both scripts need Python 3 and network access to your Groundcover instance. They use the same environment variables:

- `GROUNDCOVER_API_KEY`: Your Groundcover API key (required)
- `GROUNDCOVER_BACKEND_ID`: Your Groundcover backend ID (required)
- `GROUNDCOVER_BASE_URL`: Base URL for your Groundcover instance. The dashboard script defaults to `https://api.groundcover.com`. The monitor script defaults to `https://app.groundcover.com`. Both hosts serve the same API. Self-hosted deployments should set this to their own API URL.

## Dashboards

`generate-terraform-dashboards.py` follows the [Dashboards API](https://docs.groundcover.com/reference/remote-access-and-apis/api-examples/dashboards-api): it lists active dashboards with `GET /api/dashboards?status=active`, loads any missing preset with `GET /api/dashboards/{id}`, and writes `groundcover_dashboard` resources. The preset is the JSON string the API stores, not a nested object.

Catalog installs are skipped. Their content follows the catalog template, and the API rejects edits to them. Set `GROUNDCOVER_INCLUDE_CATALOG=1` to export those too.

```bash
export GROUNDCOVER_API_KEY="your-api-key-here"
export GROUNDCOVER_BACKEND_ID="your-backend-id-here"
python3 generate-terraform-dashboards.py
```

The script writes a `dashboards_terraform` directory:

- `terraform.tf` — provider configuration and variables
- `dashboard_{resource_name}.tf` — one resource per dashboard

Each file includes the existing dashboard UUID and a `terraform import` command. Import before `terraform apply`. Applying without an import creates a second dashboard.

```bash
cd dashboards_terraform
export TF_VAR_groundcover_api_key="$GROUNDCOVER_API_KEY"
export TF_VAR_groundcover_backend_id="$GROUNDCOVER_BACKEND_ID"
terraform init
terraform plan
```

Preset text is escaped so dashboard variables such as `${cluster}` stay in the JSON and are not interpolated by Terraform.

## Monitors

`generate-terraform-monitors.py` reads monitors from `POST /api/monitors/summary/query` and writes one `groundcover_monitor` resource per monitor, using the YAML document the Terraform provider expects.

## Usage

### 1. Set Environment Variables

```bash
export GROUNDCOVER_API_KEY="your-api-key-here"
export GROUNDCOVER_BACKEND_ID="your-backend-id-here"
```

### 2. Run the Script

```bash
python3 generate-terraform-monitors.py
```

Or make it executable and run directly:

```bash
chmod +x generate-terraform-monitors.py
./generate-terraform-monitors.py
```

### 3. Output

The script generates a `monitors_terraform` directory containing:

- `terraform.tf` - Terraform provider configuration and variable definitions
- `monitor_{resource_name}.tf` - Individual Terraform resource files for each monitor

Each monitor gets its own file, making it easier to manage and version control individual monitor configurations.

### 4. Use the Generated Terraform

After generating the Terraform files, navigate to the output directory and use Terraform to manage your monitors:

```bash
# Navigate to the generated directory
cd monitors_terraform

# Set Terraform variables (or use terraform.tfvars)
export TF_VAR_groundcover_api_key="your-api-key-here"
export TF_VAR_groundcover_backend_id="your-backend-id-here"

# Initialize Terraform
terraform init

# Review the planned changes
terraform plan

# Apply the configuration
terraform apply
```

## How It Works

1. **API Connection**: The script makes a POST request to `/api/monitors/summary/query` to fetch monitors from Groundcover
2. **Data Transformation**: Converts monitor JSON data into YAML format required by the Terraform provider
3. **Resource Generation**: Creates Terraform resource blocks with sanitized resource names
4. **File Output**: 
   - Creates a `monitors_terraform` directory
   - Writes provider configuration to `terraform.tf`
   - Creates individual `monitor_{resource_name}.tf` files for each monitor

## Features

- Automatically handles duplicate monitor names by appending counters
- Sanitizes monitor names to valid Terraform resource identifiers
- Converts monitor configurations to the correct YAML format
- Creates individual files for each monitor resource for easier management
- Organizes all Terraform files in a dedicated `monitors_terraform` directory
- Includes complete Terraform provider setup in the output
- Provides helpful error messages if API connection fails

## Troubleshooting

If a script fails to fetch monitors or dashboards:

1. Verify your API credentials are correct
2. Check network connectivity to your Groundcover instance
3. Ensure the Backend ID is correct
4. Verify the API endpoint is accessible (`/api/monitors/summary/query` or `/api/dashboards`)
5. Check that you have permission to read that resource type

## License

See LICENSE file for details.