package com.daragent.data.generation

import com.daragent.core.network.GenerationApi
import com.daragent.core.network.model.GenerationDto
import com.daragent.core.network.model.StartGenerationRequest
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class GenerationRepository @Inject constructor(
    private val generationApi: GenerationApi,
) {
    suspend fun getGenerations(status: String? = null): Result<List<GenerationDto>> {
        return runCatching {
            val response = generationApi.getGenerations(status)
            if (response.isSuccessful) {
                response.body() ?: emptyList()
            } else {
                throw Exception("Failed to get generations: ${response.code()}")
            }
        }
    }

    suspend fun getGeneration(id: String): Result<GenerationDto> {
        return runCatching {
            val response = generationApi.getGeneration(id)
            if (response.isSuccessful) {
                response.body() ?: throw Exception("Empty body")
            } else {
                throw Exception("Failed to get generation: ${response.code()}")
            }
        }
    }

    /** Starts generation via POST /api/v1/generations/projects/{project_id}. */
    suspend fun createGeneration(
        projectId: String,
        type: String = "video_lite",
        briefId: String? = null,
        photoUrl: String? = null,
    ): Result<GenerationDto> {
        return runCatching {
            require(projectId.isNotBlank()) {
                "project_id is required by POST /api/v1/generations/projects/{project_id}"
            }
            val variables = buildMap {
                briefId?.let { put("template_version_id", it) }
                photoUrl?.let { put("photo_url", it) }
            }
            val request = StartGenerationRequest(
                forceRegenerate = type == "force_regenerate",
                variables = if (variables.isEmpty()) null else variables,
            )
            val response = generationApi.createGeneration(projectId, request)
            if (response.isSuccessful) {
                response.body() ?: throw Exception("Empty body")
            } else {
                throw Exception("Failed to create generation: ${response.code()}")
            }
        }
    }
}
