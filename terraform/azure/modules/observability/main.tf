terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = ">= 3.100, < 5.0"
    }
  }
}

locals {
  tags = {
    dpe_tenant      = var.dpe_tenant
    dpe_project     = var.dpe_project
    dpe_environment = var.dpe_environment
  }
}

# Self-managed observability VM on the private workload subnet. Install DataObs components with the repo Ansible roles.
# NICs have no public IP address.
resource "azurerm_network_interface" "this" {
  count               = var.node_count
  name                = "${var.name}-${count.index}-nic"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = local.tags

  ip_configuration {
    name                          = "private"
    subnet_id                     = var.subnet_id
    private_ip_address_allocation = "Dynamic"
  }
}

resource "azurerm_linux_virtual_machine" "this" {
  count                           = var.node_count
  name                            = "${var.name}-${count.index}"
  location                        = var.location
  resource_group_name             = var.resource_group_name
  size                            = var.vm_size
  admin_username                  = "dpeadmin"
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.this[count.index].id]
  tags                            = local.tags

  admin_ssh_key {
    username   = "dpeadmin"
    public_key = var.admin_ssh_public_key
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "Premium_LRS"
    disk_size_gb         = var.disk_size
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "0001-com-ubuntu-server-jammy"
    sku       = "22_04-lts-gen2"
    version   = "latest"
  }
}
