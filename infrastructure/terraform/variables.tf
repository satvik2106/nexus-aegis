variable "name" {
  type    = string
  default = "nexus-aegis"
}

variable "region" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type        = list(string)
  description = "Subnets in at least two availability zones, without public routes."
}

variable "app_security_group_id" {
  type        = string
  description = "Security group of the workload (for example the EKS node group)."
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.medium"
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.small"
}

variable "highly_available" {
  type    = bool
  default = false
}
