# Hive Server on an Oracle Cloud Always Free VM, in the owner's own tenancy.
# One click: the "Deploy to Oracle Cloud" link (Hive-Oracle.zip on Releases, schema.yaml for its form) runs this in Oracle's
# Resource Manager, which fills in tenancy, compartment and region. bootstrap.py installs Hive on first boot, and the stack's
# "Finish setup" button (setup_url) opens a private page where the owner signs the server in to their Tailscale account.
# provision.sh runs the same configuration from Oracle Cloud Shell.

terraform {
  required_providers {
    oci    = { source = "oracle/oci" }
    random = { source = "hashicorp/random" }
  }
}

variable "tenancy_ocid" { type = string }
variable "compartment_ocid" { type = string }
variable "region" { type = string }

variable "ai" {
  type        = string
  default     = "claude"
  description = "The AI Hive's agents start with: claude (Claude Code) or codex (ChatGPT). Both are installed."
}
variable "availability_domain" {
  type    = string
  default = ""
}
# Both shapes are Always Free. Arm (A1) is the roomy one but is often out of capacity; the AMD micro (1 GB, two per
# tenancy) is nearly always available, and bootstrap.py gives it swap so Hive and one agent fit.
variable "shape" {
  type    = string
  default = "VM.Standard.A1.Flex"
}
# Always Free covers 2 OCPUs and 12 GB of Arm (A1) in total, across every A1 VM in the tenancy.
variable "ocpus" {
  type    = number
  default = 2
}
variable "memory_in_gbs" {
  type    = number
  default = 12
}
variable "ssh_public_key" {
  type    = string
  default = ""
}
variable "ssh_ingress_cidr" {
  type        = string
  default     = ""
  description = "Leave empty for no SSH. Otherwise your public IP/CIDR, e.g. 203.0.113.10/32"
}
# Cloud Shell (provision.sh) signs in with a session token; Resource Manager signs in by itself.
variable "oci_auth" {
  type    = string
  default = null
}
variable "oci_profile" {
  type    = string
  default = null
}

provider "oci" {
  region              = var.region
  auth                = var.oci_auth
  config_file_profile = var.oci_profile
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

# The AMD micro is only offered in some availability domains: use the first one that has the chosen shape.
data "oci_core_shapes" "ad" {
  for_each            = toset([for ad in data.oci_identity_availability_domains.ads.availability_domains : ad.name])
  compartment_id      = var.compartment_ocid
  availability_domain = each.value
  filter {
    name   = "name"
    values = [var.shape]
  }
}

locals {
  shape_ads = sort([for ad, s in data.oci_core_shapes.ad : ad if length(s.shapes) > 0])
  ad = var.availability_domain != "" ? var.availability_domain : (
    length(local.shape_ads) > 0 ? local.shape_ads[0] : data.oci_identity_availability_domains.ads.availability_domains[0].name
  )
}

data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = var.shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

resource "random_string" "claim" {
  length  = 32
  special = false
}

resource "oci_core_vcn" "hive" {
  compartment_id = var.compartment_ocid
  display_name   = "hive-vcn"
  cidr_block     = "10.0.0.0/16"
  dns_label      = "hivevcn"
}

resource "oci_core_internet_gateway" "igw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.hive.id
  display_name   = "hive-igw"
  enabled        = true
}

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.hive.id
  display_name   = "hive-public-routes"

  route_rules {
    network_entity_id = oci_core_internet_gateway.igw.id
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
  }
}

resource "oci_core_security_list" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.hive.id
  display_name   = "hive-public-security"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  # The one-time setup page (bootstrap.py closes it once the server is on Tailscale). Everything after that,
  # dashboard included, is reached only over Tailscale, which needs no inbound ports.
  ingress_security_rules {
    source   = "0.0.0.0/0"
    protocol = "6"
    tcp_options {
      min = 80
      max = 80
    }
  }

  dynamic "ingress_security_rules" {
    for_each = var.ssh_ingress_cidr == "" ? [] : [var.ssh_ingress_cidr]
    content {
      source   = ingress_security_rules.value
      protocol = "6"
      tcp_options {
        min = 22
        max = 22
      }
    }
  }
}

resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.hive.id
  display_name               = "hive-public-subnet"
  cidr_block                 = "10.0.1.0/24"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.public.id]
  prohibit_public_ip_on_vnic = false
  dns_label                  = "public"
}

resource "oci_core_instance" "hive" {
  compartment_id      = var.compartment_ocid
  availability_domain = local.ad
  display_name        = "hive-server"
  shape               = var.shape

  dynamic "shape_config" {
    for_each = var.shape == "VM.Standard.A1.Flex" ? [1] : []
    content {
      ocpus         = var.ocpus
      memory_in_gbs = var.memory_in_gbs
    }
  }

  source_details {
    source_type = "image"
    source_id   = data.oci_core_images.ubuntu.images[0].id
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.public.id
    assign_public_ip = true
    hostname_label   = "hive"
  }

  metadata = merge(
    {
      user_data  = base64encode(file("${path.module}/bootstrap.py"))
      hive_claim = random_string.claim.result
      hive_ai    = var.ai
    },
    var.ssh_public_key == "" ? {} : { ssh_authorized_keys = var.ssh_public_key },
  )
}

# The token is the setup page's only lock, and the owner needs it in this link, so it's a plain (not sensitive) value.
output "setup_url" {
  value = "http://${oci_core_instance.hive.public_ip}/${random_string.claim.result}"
}

output "public_ip" {
  value = oci_core_instance.hive.public_ip
}
