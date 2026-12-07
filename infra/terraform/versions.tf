terraform {
  required_version = ">= 1.17"

  # State in Oracle Object Storage. The namespace and credentials come from backend.hcl
  # (gitignored; see backend.hcl.example) or, in GitHub Actions, from secrets.
  backend "oci" {
    bucket = "ghostbus-tfstate"
    key    = "terraform.tfstate"
  }

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 9.0"
    }
  }
}

provider "oci" {
  tenancy_ocid     = var.tenancy_ocid
  user_ocid        = var.user_ocid
  fingerprint      = var.fingerprint
  private_key_path = var.private_key_path
  region           = var.region
}
