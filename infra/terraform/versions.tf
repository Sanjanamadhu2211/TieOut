terraform {
  required_version = ">= 1.5.0"

  required_providers {
    vercel = {
      source  = "vercel/vercel"
      version = "5.2.0"
    }
  }
}

provider "vercel" {}
